from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from .config import settings
from .media import (
    IMAGE_EXTS,
    VIDEO_EXTS,
    blur_privacy_regions,
    extract_sharp_frames,
    generate_before_after_card,
)
from .schemas import (
    BuildingPassport,
    CaptureJobStatus,
    ChangelogEntry,
    LastMilePoint,
    LastMilePointCreate,
    PassportVersion,
    PendingSubmission,
    ValidationReport,
)
from .routing import compute_last_mile_route
from .security import guard
from .storage import store, utc_now_iso
from .validator import VALIDATOR_VERSION, evaluate_submission
from .vlm import analyze_frames_with_vlm, merge_extraction_into_passport

app = FastAPI(
    title="OpenGISKZ API",
    version="0.1.0",
    description="Открытая самопополняемая 3D-карта Астаны: OSM + параметрические JSON-паспорта зданий.",
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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


async def _process_capture_job(
    job_id: str,
    media_path: Path,
    source_kind: str,
    osm_id: str,
    lat: float | None,
    lon: float | None,
    heading: float | None,
    contributor: str,
    note: str | None,
) -> None:
    job = store.get_job(job_id)
    if not job:
        return

    bldg = store.get_osm_building(osm_id)
    if not bldg:
        _update_job(
            job,
            status="failed",
            progress=100,
            stage_label="Здание не найдено",
            error=f"Здание {osm_id} не найдено в квадрате Астаны",
        )
        return

    props = bldg["properties"]
    b_label = props.get("name") or props.get("address") or osm_id

    try:
        _update_job(
            job,
            status="extracting_frames",
            progress=20,
            stage_label="Нарезаем и отбираем самые резкие кадры (ffmpeg)...",
            osm_id=osm_id,
            building_label=b_label,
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

        _update_job(
            job,
            status="analyzing_vlm",
            progress=68,
            stage_label=f"ИИ-агент ({settings.active_vlm_mode()}) извлекает фасад, подъезды и вывески...",
        )
        extraction, provider_used = await analyze_frames_with_vlm(frames, props, user_note=note)

        # Save hero preview frame into served folder
        hero_frame = frames[len(frames) // 2]
        preview_filename = f"{job_id}_preview.jpg"
        preview_dst = settings.uploads_dir / preview_filename
        preview_dst.write_bytes(hero_frame.read_bytes())
        preview_url = f"/api/media/uploads/{preview_filename}"

        existing = store.get_passport(osm_id)
        validation = evaluate_submission(
            extraction=extraction,
            building_props=props,
            existing_passport=existing,
            hero_frame=hero_frame,
            seen_hashes=store.list_seen_hashes(),
            capture_lat=lat,
            capture_lon=lon,
            vlm_provider=provider_used,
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

        card_filename = f"{job_id}_before_after.png"
        card_dst = settings.cards_dir / card_filename
        card_url = f"/api/media/cards/{card_filename}"

        passport = merge_extraction_into_passport(
            osm_id=osm_id,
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
            sub = store.save_pending_submission(passport, validation)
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
    except Exception as exc:
        _update_job(
            job,
            status="failed",
            progress=100,
            stage_label="Ошибка обработки",
            error=str(exc),
        )


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "vlm_mode": settings.active_vlm_mode(),
        "validator_version": VALIDATOR_VERSION,
        "vlm_daily_budget": guard.vlm_budget_status(),
        "buildings_total": store.building_count(),
        "buildings_digitized": len(store.list_passports()),
        "pending_moderation": len(store.list_pending_submissions("pending_review")),
    }


@app.get("/api/stats")
def stats() -> dict[str, Any]:
    return store.get_stats()


@app.get("/api/buildings")
def get_buildings() -> dict[str, Any]:
    return store.get_merged_buildings_geojson()


@app.get("/api/layers/{layer_name}")
def get_layer(layer_name: str) -> dict[str, Any]:
    if layer_name not in {"entrances", "barriers", "pois", "ways", "last_mile"}:
        raise HTTPException(status_code=404, detail="Неизвестный слой")
    return store.get_merged_layer_geojson(layer_name)


@app.get("/api/search")
def search_places(
    q: str = Query(..., min_length=1, max_length=120),
    limit: int = Query(default=10, ge=1, le=25),
) -> dict[str, Any]:
    return {"query": q, "results": store.search_places(q, limit=limit)}


@app.get("/api/route")
async def route_to_door(
    start_lat: float = Query(..., ge=-90, le=90),
    start_lon: float = Query(..., ge=-180, le=180),
    target_osm_id: str | None = Query(default=None),
    entrance_ref: str | None = Query(default=None),
    end_lat: float | None = Query(default=None, ge=-90, le=90),
    end_lon: float | None = Query(default=None, ge=-180, le=180),
    mode: str = Query(default="car_to_door", pattern="^(car_to_door|foot)$"),
) -> dict[str, Any]:
    try:
        return await compute_last_mile_route(
            store,
            start_lat=start_lat,
            start_lon=start_lon,
            target_osm_id=target_osm_id,
            entrance_ref=entrance_ref,
            end_lat=end_lat,
            end_lon=end_lon,
            mode=mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/last-mile", response_model=list[LastMilePoint])
def list_last_mile(osm_id: str | None = Query(default=None)) -> list[LastMilePoint]:
    return store.list_last_mile_points(osm_id=osm_id)


@app.post("/api/last-mile", response_model=LastMilePoint)
def create_last_mile_point(request: Request, payload: LastMilePointCreate) -> LastMilePoint:
    guard.check_rate_limit(request, "last_mile_pin", settings.max_pins_per_ip_per_hour)
    return store.add_last_mile_point(payload)


@app.get("/api/buildings/{osm_id:path}/history", response_model=list[PassportVersion])
def get_building_history(osm_id: str) -> list[PassportVersion]:
    return store.list_passport_history(osm_id)


@app.post("/api/buildings/{osm_id:path}/rollback/{version_id}", response_model=BuildingPassport)
def rollback_building_passport(request: Request, osm_id: str, version_id: int) -> BuildingPassport:
    guard.verify_admin(request)
    restored = store.rollback_passport(osm_id, version_id)
    if not restored:
        raise HTTPException(status_code=404, detail="Версия паспорта не найдена")
    return restored


@app.get("/api/moderation/pending", response_model=list[PendingSubmission])
def list_pending_moderation() -> list[PendingSubmission]:
    return store.list_pending_submissions("pending_review")


@app.post("/api/moderation/{submission_id}/approve", response_model=PendingSubmission)
def approve_submission(request: Request, submission_id: str) -> PendingSubmission:
    guard.verify_admin(request)
    sub = store.review_pending_submission(submission_id, approve=True)
    if not sub:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return sub


@app.post("/api/moderation/{submission_id}/reject", response_model=PendingSubmission)
def reject_submission(request: Request, submission_id: str) -> PendingSubmission:
    guard.verify_admin(request)
    sub = store.review_pending_submission(submission_id, approve=False)
    if not sub:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    return sub


@app.get("/api/changelog", response_model=list[ChangelogEntry])
def get_changelog(limit: int = Query(default=40, ge=1, le=100)) -> list[ChangelogEntry]:
    return store.list_changelog(limit=limit)


@app.get("/api/export/geojson")
def export_open_geojson() -> JSONResponse:
    data = store.export_open_geojson()
    return JSONResponse(
        content=data,
        headers={
            "Content-Disposition": 'attachment; filename="opengiskz-astana-open-data.geojson"',
            "X-OpenGISKZ-License": "ODbL-1.0 / CC0-1.0",
        },
    )


@app.get("/api/export/osm-change")
def export_osm_change() -> Response:
    xml_data = store.export_osm_change_xml()
    return Response(
        content=xml_data,
        media_type="application/xml; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="opengiskz-astana.osc"',
            "X-OpenGISKZ-License": "ODbL-1.0",
        },
    )


@app.get("/api/buildings/nearest")
def nearest_buildings(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    heading: float | None = Query(default=None, ge=0, le=360),
    limit: int = Query(default=6, ge=1, le=20),
) -> dict[str, Any]:
    items = store.find_nearest_buildings(lat=lat, lon=lon, heading=heading, limit=limit)
    return {"lat": lat, "lon": lon, "heading": heading, "candidates": items}


@app.get("/api/buildings/{osm_id:path}")
def get_building_detail(osm_id: str) -> dict[str, Any]:
    feat = store.get_osm_building(osm_id)
    if not feat:
        raise HTTPException(status_code=404, detail="Здание не найдено")
    passport = store.get_passport(osm_id)
    return {
        "osm_id": osm_id,
        "osm": feat["properties"],
        "geometry": feat["geometry"],
        "passport": passport.model_dump() if passport else None,
    }


@app.post("/api/capture", response_model=CaptureJobStatus)
async def capture_building(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    osm_id: str | None = Form(default=None),
    lat: float | None = Form(default=None),
    lon: float | None = Form(default=None),
    heading: float | None = Form(default=None),
    contributor: str = Form(default="Житель Астаны"),
    note: str | None = Form(default=None),
) -> CaptureJobStatus:
    guard.check_rate_limit(request, "capture", settings.max_captures_per_ip_per_hour)
    filename = file.filename or "capture.mp4"
    ext = Path(filename).suffix.lower() or ".mp4"
    if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Неподдерживаемый формат {ext}. Загрузите видео (mp4/mov/webm) или фото (jpg/png/webp).",
        )

    # Resolve target building either explicitly or from GPS + heading
    target_osm_id = (osm_id or "").strip()
    if target_osm_id:
        if not store.get_osm_building(target_osm_id):
            raise HTTPException(status_code=404, detail=f"Здание {target_osm_id} не найдено на карте")
    elif lat is not None and lon is not None:
        nearest = store.find_nearest_buildings(lat=lat, lon=lon, heading=heading, limit=1)
        if not nearest:
            raise HTTPException(status_code=404, detail="Поблизости не найдено зданий в витринном квадрате")
        target_osm_id = nearest[0]["osm_id"]
    else:
        raise HTTPException(
            status_code=400,
            detail="Укажите здание на карте (osm_id) или передайте GPS-координаты (lat, lon).",
        )

    job_id = uuid.uuid4().hex[:12]
    job_dir = settings.uploads_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    saved_path = job_dir / f"source{ext}"

    max_bytes = settings.max_upload_mb * 1024 * 1024
    content = await file.read(max_bytes + 1)
    if not content:
        raise HTTPException(status_code=400, detail="Пустой файл")
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Файл превышает лимит {settings.max_upload_mb} МБ. Снимите ролик 10–15 секунд.",
        )
    saved_path.write_bytes(content)

    source_kind = "phone_photo" if ext in IMAGE_EXTS else "phone_video"
    bldg = store.get_osm_building(target_osm_id)
    b_label = (bldg["properties"].get("name") or bldg["properties"].get("address") or target_osm_id) if bldg else target_osm_id
    now = utc_now_iso()

    job = CaptureJobStatus(
        job_id=job_id,
        status="queued",
        progress=5,
        stage_label="Файл получен, запускаем ИИ-воркер...",
        osm_id=target_osm_id,
        building_label=b_label,
        created_at=now,
        updated_at=now,
    )
    store.save_job(job)

    background_tasks.add_task(
        _process_capture_job,
        job_id,
        saved_path,
        source_kind,
        target_osm_id,
        lat,
        lon,
        heading,
        contributor,
        note,
    )
    return job


@app.get("/api/jobs/{job_id}", response_model=CaptureJobStatus)
def get_job_status(job_id: str) -> CaptureJobStatus:
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    return job


@app.get("/api/jobs", response_model=list[CaptureJobStatus])
def list_recent_jobs(limit: int = Query(default=15, ge=1, le=50)) -> list[CaptureJobStatus]:
    return store.list_jobs(limit=limit)


@app.get("/api/media/{subdir}/{filename}")
def serve_media(subdir: str, filename: str) -> FileResponse:
    if subdir not in {"uploads", "cards"}:
        raise HTTPException(status_code=404, detail="Not found")
    safe_name = Path(filename).name
    base = settings.uploads_dir if subdir == "uploads" else settings.cards_dir
    target = base / safe_name
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Файл не найден")
    return FileResponse(target)
