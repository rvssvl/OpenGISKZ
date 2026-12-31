from __future__ import annotations

from contextlib import asynccontextmanager
import uuid
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from .config import settings
from .media import IMAGE_EXTS, VIDEO_EXTS
from .queue_worker import process_capture_payload, queue_runner
from .routing import compute_last_mile_route
from .schemas import (
    BuildingPassport,
    CaptureJobStatus,
    ChangelogEntry,
    ContributorTrust,
    LastMilePoint,
    LastMilePointCreate,
    PassportVersion,
    PendingSubmission,
)
from .security import guard
from .storage import store, utc_now_iso
from .validator import VALIDATOR_VERSION


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    queue_runner.start()
    try:
        yield
    finally:
        await queue_runner.stop()


app = FastAPI(
    title="OpenGISKZ API",
    version="0.2.0",
    description="Открытая самопополняемая карта «последней мили» и 3D Астаны: OSM + JSON-паспорта + открытый анти-фейк валидатор + очередь воркера.",
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "vlm_mode": settings.active_vlm_mode(),
        "validator_version": VALIDATOR_VERSION,
        "vlm_daily_budget": guard.vlm_budget_status(),
        "queue": store.queue_stats(),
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


@app.get("/api/contributors/{contributor_id}", response_model=ContributorTrust)
def get_contributor_status(contributor_id: str) -> ContributorTrust:
    return store.get_contributor_trust(contributor_id)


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
        "last_mile_points": [pt.model_dump() for pt in store.list_last_mile_points(osm_id=osm_id)],
    }


@app.post("/api/capture", response_model=CaptureJobStatus)
async def capture_media(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    capture_kind: str = Form(default="building"),
    osm_id: str | None = Form(default=None),
    lat: float | None = Form(default=None),
    lon: float | None = Form(default=None),
    heading: float | None = Form(default=None),
    contributor: str = Form(default="Житель Астаны"),
    contributor_id: str | None = Form(default=None),
    note: str | None = Form(default=None),
) -> CaptureJobStatus:
    guard.check_rate_limit(request, "capture", settings.max_captures_per_ip_per_hour)
    if capture_kind not in {"building", "last_mile"}:
        raise HTTPException(status_code=400, detail="capture_kind должен быть 'building' или 'last_mile'")

    user_key = (contributor_id or request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "local")).strip()
    if store.count_active_queued_for_user(user_key) >= settings.max_queued_per_user:
        raise HTTPException(
            status_code=429,
            detail=f"У вас уже {settings.max_queued_per_user} задач(и) в очереди. Дождитесь завершения текущей обработки.",
        )

    filename = file.filename or "capture.mp4"
    ext = Path(filename).suffix.lower() or ".mp4"
    if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Неподдерживаемый формат {ext}. Загрузите видео (mp4/mov/webm) или фото (jpg/png/webp).",
        )

    target_osm_id = (osm_id or "").strip() or None
    b_label: str | None = None

    if capture_kind == "building":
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
        bldg = store.get_osm_building(target_osm_id)
        b_label = (bldg["properties"].get("name") or bldg["properties"].get("address") or target_osm_id) if bldg else target_osm_id
    else:
        if lat is None or lon is None:
            raise HTTPException(
                status_code=400,
                detail="Для отметки дороги/заезда/шлагбаума передайте GPS-координаты (lat, lon).",
            )
        b_label = "Точка последней мили"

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
    now = utc_now_iso()
    payload = {
        "capture_kind": capture_kind,
        "media_path": str(saved_path),
        "source_kind": source_kind,
        "osm_id": target_osm_id,
        "lat": lat,
        "lon": lon,
        "heading": heading,
        "contributor": contributor,
        "contributor_id": contributor_id,
        "note": note,
    }

    queue_pos = store.enqueue_capture(job_id, user_key, payload)
    job = CaptureJobStatus(
        job_id=job_id,
        capture_kind=capture_kind,  # type: ignore[arg-type]
        status="queued",
        progress=5,
        queue_position=queue_pos,
        stage_label=f"В очереди (#{queue_pos}), скоро запустим ИИ-воркер...",
        osm_id=target_osm_id,
        building_label=b_label,
        created_at=now,
        updated_at=now,
    )
    store.save_job(job)

    if queue_runner._tasks:
        queue_runner.notify()
    else:
        # Fallback for unit tests running without ASGI lifespan startup
        async def _run_single() -> None:
            claimed = store.claim_next_queued_capture()
            if claimed:
                await process_capture_payload(claimed[0], claimed[1])

        background_tasks.add_task(_run_single)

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
