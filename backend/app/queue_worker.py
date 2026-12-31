"""Durable SQLite-backed FIFO capture queue worker for OpenGISKZ.

Limits concurrent ffmpeg + VLM processing to `settings.worker_concurrency` (default 2)
so sudden viral traffic spikes (web + Telegram bot) never overwhelm the VPS.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from .config import settings
from .media import blur_privacy_regions, extract_sharp_frames, generate_before_after_card
from .schemas import BuildingPassport, CaptureJobStatus, LastMilePoint, ValidationReport
from .storage import store, utc_now_iso
from .validator import evaluate_last_mile_submission, evaluate_submission
from .vlm import (
    analyze_frames_with_vlm,
    analyze_last_mile_with_vlm,
    merge_extraction_into_passport,
)


def _update_job(
    job: CaptureJobStatus,
    *,
    status: str,
    progress: int,
    stage_label: str,
    osm_id: str | None = None,
    building_label: str | None = None,
    passport: BuildingPassport | None = None,
    last_mile_point: LastMilePoint | None = None,
    validation: ValidationReport | None = None,
    submission_id: str | None = None,
    card_url: str | None = None,
    preview_url: str | None = None,
    error: str | None = None,
) -> CaptureJobStatus:
    job.status = status  # type: ignore[assignment]
    job.progress = progress
    job.stage_label = stage_label
    if osm_id is not None:
        job.osm_id = osm_id
    if building_label is not None:
        job.building_label = building_label
    if passport is not None:
        job.passport = passport
    if last_mile_point is not None:
        job.last_mile_point = last_mile_point
    if validation is not None:
        job.validation = validation
    if submission_id is not None:
        job.submission_id = submission_id
    if card_url is not None:
        job.card_url = card_url
    if preview_url is not None:
        job.preview_url = preview_url
    if error is not None:
        job.error = error
    job.updated_at = utc_now_iso()
    store.save_job(job)
    return job


async def process_capture_payload(job_id: str, payload: dict[str, Any]) -> None:
    """Process one queued capture item (either `building` or `last_mile`)."""
    job = store.get_job(job_id)
    if not job:
        store.complete_queued_capture(job_id, "failed")
        return

    capture_kind = payload.get("capture_kind", "building")
    media_path = Path(payload["media_path"])
    source_kind = payload.get("source_kind", "phone_photo")
    osm_id = payload.get("osm_id")
    lat = payload.get("lat")
    lon = payload.get("lon")
    heading = payload.get("heading")
    contributor = payload.get("contributor") or "Житель Астаны"
    contributor_id = payload.get("contributor_id")
    note = payload.get("note")

    # Determine trust level (anonymous web captures without contributor_id default to 1 for local/MVP;
    # Telegram / identified contributors start at 0 until 3 approved contributions)
    trust_level = 1
    if contributor_id:
        trust = store.get_contributor_trust(contributor_id, contributor)
        if trust.is_banned:
            _update_job(
                job,
                status="rejected",
                progress=100,
                stage_label="Участник заблокирован за спам",
                error="Аккаунт ограничен из-за серии отклонённых фейковых заявок.",
            )
            store.complete_queued_capture(job_id, "done")
            return
        trust_level = trust.trust_level

    try:
        _update_job(
            job,
            status="extracting_frames",
            progress=20,
            stage_label="Нарезаем и отбираем самые резкие кадры (ffmpeg)...",
        )
        frames_dir = settings.uploads_dir / job_id / "frames"
        frames = await asyncio.to_thread(extract_sharp_frames, media_path, frames_dir, 5)

        _update_job(
            job,
            status="blurring_privacy",
            progress=42,
            stage_label="Авто-блюр лиц и госномеров на кадрах...",
        )
        blurred_count = await asyncio.to_thread(blur_privacy_regions, frames)

        hero_frame = frames[len(frames) // 2]
        preview_filename = f"{job_id}_preview.jpg"
        preview_dst = settings.uploads_dir / preview_filename
        preview_dst.write_bytes(hero_frame.read_bytes())
        preview_url = f"/api/media/uploads/{preview_filename}"

        if capture_kind == "last_mile":
            await _finish_last_mile(
                job=job,
                frames=frames,
                hero_frame=hero_frame,
                source_media=media_path,
                preview_url=preview_url,
                lat=lat,
                lon=lon,
                osm_id=osm_id,
                contributor=contributor,
                contributor_id=contributor_id,
                source_kind=source_kind,
                note=note,
                trust_level=trust_level,
            )
        else:
            await _finish_building(
                job=job,
                frames=frames,
                hero_frame=hero_frame,
                source_media=media_path,
                preview_dst=preview_dst,
                preview_url=preview_url,
                osm_id=osm_id,
                lat=lat,
                lon=lon,
                heading=heading,
                contributor=contributor,
                contributor_id=contributor_id,
                source_kind=source_kind,
                note=note,
                blurred_count=blurred_count,
                trust_level=trust_level,
            )
        store.complete_queued_capture(job_id, "done")
    except Exception as exc:
        _update_job(
            job,
            status="failed",
            progress=100,
            stage_label="Ошибка обработки",
            error=str(exc),
        )
        store.complete_queued_capture(job_id, "failed")


async def _finish_last_mile(
    *,
    job: CaptureJobStatus,
    frames: list[Path],
    hero_frame: Path,
    source_media: Path,
    preview_url: str,
    lat: float | None,
    lon: float | None,
    osm_id: str | None,
    contributor: str,
    contributor_id: str | None,
    source_kind: str,
    note: str | None,
    trust_level: int,
) -> None:
    if lat is None or lon is None:
        raise ValueError("Для отметки проезда/подъезда/шлагбаума нужны координаты (lat, lon)")

    nearby = store.find_nearest_buildings(lat, lon, limit=3)
    nearby_lines = [
        f"- {c['label']} ({c['osm_id']}), {c['distance_m']} м" for c in nearby
    ]
    nearby_ctx = "\n".join(nearby_lines) or "Открытый участок дороги / двора"
    linked_osm = osm_id or (nearby[0]["osm_id"] if nearby and nearby[0]["distance_m"] <= 75.0 else None)

    _update_job(
        job,
        status="analyzing_vlm",
        progress=68,
        stage_label=f"ИИ ({settings.active_vlm_mode()}) разбирает заезд, шлагбаум или вход...",
        osm_id=linked_osm,
    )
    extraction, provider_used = await analyze_last_mile_with_vlm(frames, nearby_ctx, user_note=note)

    validation = evaluate_last_mile_submission(
        extraction=extraction,
        hero_frame=hero_frame,
        source_media=source_media,
        seen_hashes=store.list_seen_hashes(),
        claimed_lat=lat,
        claimed_lon=lon,
        vlm_provider=provider_used,
        trust_level=trust_level,
    )

    if validation.status == "rejected":
        _update_job(
            job,
            status="rejected",
            progress=100,
            stage_label="Отклонено открытым анти-фейк валидатором",
            validation=validation,
            preview_url=preview_url,
            error=" ".join(validation.reasons),
        )
        return

    point = LastMilePoint(
        id=f"lm_{uuid.uuid4().hex[:10]}",
        kind=extraction.kind,
        lat=round(lat, 6),
        lon=round(lon, 6),
        osm_id=linked_osm,
        ref=extraction.ref or "Точка логистики",
        flats=extraction.flats,
        access=extraction.access,
        side=extraction.side,
        has_ramp=extraction.has_ramp,
        note=extraction.note or note,
        contributor=contributor,
        preview_url=preview_url,
        source=source_kind,
        created_at=utc_now_iso(),
    )

    if validation.status == "pending_review":
        sub = store.save_pending_submission(
            validation=validation,
            last_mile_point=point,
            contributor_id=contributor_id,
        )
        _update_job(
            job,
            status="pending_review",
            progress=100,
            stage_label="Точка последней мили отправлена модераторам на быструю проверку.",
            last_mile_point=point,
            validation=validation,
            submission_id=sub.submission_id,
            preview_url=preview_url,
        )
        return

    store.save_existing_last_mile_point(point, frame_phash=validation.frame_phash)
    _update_job(
        job,
        status="done",
        progress=100,
        stage_label="Готово! Точка последней мили добавлена на карту и в экспорт OSM.",
        last_mile_point=point,
        validation=validation,
        preview_url=preview_url,
    )


async def _finish_building(
    *,
    job: CaptureJobStatus,
    frames: list[Path],
    hero_frame: Path,
    source_media: Path,
    preview_dst: Path,
    preview_url: str,
    osm_id: str | None,
    lat: float | None,
    lon: float | None,
    heading: float | None,
    contributor: str,
    contributor_id: str | None,
    source_kind: str,
    note: str | None,
    blurred_count: int,
    trust_level: int,
) -> None:
    bldg = store.get_osm_building(osm_id or "")
    if not bldg:
        raise ValueError(f"Здание {osm_id} не найдено в квадрате Астаны")
    props = bldg["properties"]
    b_label = props.get("name") or props.get("address") or osm_id

    _update_job(
        job,
        status="analyzing_vlm",
        progress=68,
        stage_label=f"ИИ-агент ({settings.active_vlm_mode()}) извлекает фасад, подъезды и вывески...",
        osm_id=osm_id,
        building_label=b_label,
    )
    extraction, provider_used = await analyze_frames_with_vlm(frames, props, user_note=note)

    existing = store.get_passport(osm_id or "")
    validation = evaluate_submission(
        extraction=extraction,
        building_props=props,
        existing_passport=existing,
        hero_frame=hero_frame,
        source_media=source_media,
        seen_hashes=store.list_seen_hashes(),
        capture_lat=lat,
        capture_lon=lon,
        vlm_provider=provider_used,
        trust_level=trust_level,
    )

    if validation.status == "rejected":
        _update_job(
            job,
            status="rejected",
            progress=100,
            stage_label="Отклонено открытым анти-фейк валидатором",
            validation=validation,
            preview_url=preview_url,
            error=" ".join(validation.reasons),
        )
        return

    card_filename = f"{job.job_id}_before_after.png"
    card_dst = settings.cards_dir / card_filename
    card_url = f"/api/media/cards/{card_filename}"

    passport = merge_extraction_into_passport(
        osm_id=osm_id or "",
        building_props=props,
        extraction=extraction,
        existing=existing,
        source=source_kind,
        vlm_provider=provider_used,
        contributor=contributor,
        updated_at=utc_now_iso(),
        preview_url=preview_url,
        card_url=card_url,
        capture_lat=lat,
        capture_lon=lon,
        capture_heading=heading,
        frames_used=len(frames),
        blurred_regions=blurred_count,
        validation=validation,
    )

    _update_job(
        job,
        status="generating_card",
        progress=88,
        stage_label="Собираем карточку «Было → Стало» и обновляем 3D-карту...",
        validation=validation,
    )
    await asyncio.to_thread(generate_before_after_card, passport, props, preview_dst, card_dst)

    if validation.status == "pending_review":
        sub = store.save_pending_submission(
            passport=passport,
            validation=validation,
            contributor_id=contributor_id,
        )
        _update_job(
            job,
            status="pending_review",
            progress=100,
            stage_label="Отправлено на проверку комьюнити (не перезаписало подтверждённый дом).",
            passport=passport,
            validation=validation,
            submission_id=sub.submission_id,
            card_url=card_url,
            preview_url=preview_url,
        )
        return

    store.save_passport(passport)
    _update_job(
        job,
        status="done",
        progress=100,
        stage_label="Готово! Проверено валидатором и обновлено в 3D.",
        passport=passport,
        validation=validation,
        card_url=card_url,
        preview_url=preview_url,
    )


class CaptureQueueRunner:
    """Asyncio worker pool pulling from the durable SQLite `capture_queue` table."""

    def __init__(self) -> None:
        self._wake = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self._stopping = False

    def start(self) -> None:
        if self._tasks:
            return
        self._stopping = False
        store.recover_stuck_queue_items()
        for idx in range(max(1, settings.worker_concurrency)):
            self._tasks.append(asyncio.create_task(self._loop(idx)))
        self.notify()

    async def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        for t in self._tasks:
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def notify(self) -> None:
        self._wake.set()

    async def _loop(self, worker_idx: int) -> None:
        while not self._stopping:
            claimed = store.claim_next_queued_capture()
            if claimed is None:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
                continue
            job_id, payload = claimed
            await process_capture_payload(job_id, payload)


queue_runner = CaptureQueueRunner()
