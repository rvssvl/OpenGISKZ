"""Open, versioned anti-fake validator for OpenGISKZ (`opengiskz-validator/v1.1`).

Security by transparent protocol (Kerckhoffs's principle):
- EXIF GPS & capture timestamp extraction (flags photos taken far from claimed point)
- 64-bit H+V perceptual dHash deduplication (blocks re-uploading identical spam/screenshots)
- Geo-proximity verification against target building centroid
- Deterministic prompt-injection & spam URL guard on VLM text outputs
- VLM street-scene, third-party watermark (2GIS/Yandex/Google), and OSM-context checks
- Contributor Trust Level support (newcomers cannot overwrite verified data without peer approval)
- Clear 3-way verdict: verified | pending_review | rejected
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import ExifTags, Image

from .schemas import BuildingPassport, LastMileVLMExtraction, VLMExtraction, ValidationReport
from .storage import haversine_m

VALIDATOR_VERSION = "opengiskz-validator/v1.1"

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.I),
    re.compile(r"игнорируй\s+(все\s+)?предыдущие\s+инструкции", re.I),
    re.compile(r"system\s*prompt|jailbreak|<script|javascript:", re.I),
    re.compile(r"https?://|t\.me/|@\w{4,}\s+казино|крипто.*заработ", re.I),
]

WATERMARK_TEXT_HINTS = ("2gis", "2гис", "яндекс карты", "yandex maps", "google street view")


def _dms_to_deg(values: Any) -> float | None:
    try:
        d, m, s = (float(v) for v in values)
        return d + (m / 60.0) + (s / 3600.0)
    except Exception:
        return None


def extract_exif_metadata(image_path: Path | None) -> tuple[float | None, float | None, str | None]:
    """Extract (lat, lon, datetime_original) from JPEG/TIFF EXIF if present."""
    if not image_path or not image_path.exists():
        return None, None, None
    try:
        with Image.open(image_path) as im:
            exif = im.getexif()
            if not exif:
                return None, None, None
            dt_orig = exif.get(36867) or exif.get(306)  # DateTimeOriginal or DateTime
            gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            if not gps_ifd:
                return None, None, str(dt_orig) if dt_orig else None

            lat_val = _dms_to_deg(gps_ifd.get(2))
            lat_ref = gps_ifd.get(1)
            lon_val = _dms_to_deg(gps_ifd.get(4))
            lon_ref = gps_ifd.get(3)

            if lat_val is not None and lat_ref == "S":
                lat_val = -lat_val
            if lon_val is not None and lon_ref == "W":
                lon_val = -lon_val
            return lat_val, lon_val, str(dt_orig) if dt_orig else None
    except Exception:
        return None, None, None


def compute_dhash(image_path: Path) -> str:
    """Compute a 64-bit combined horizontal+vertical difference hash (32b H + 32b V)."""
    with Image.open(image_path) as im:
        gray = im.convert("L").resize((9, 9), Image.Resampling.LANCZOS)
        arr = np.asarray(gray, dtype=np.int16)
    bits = 0
    for r in (0, 2, 4, 6):
        for c in range(8):
            bits = (bits << 1) | (1 if arr[r, c] > arr[r, c + 1] else 0)
    for r in range(8):
        for c in (0, 2, 4, 6):
            bits = (bits << 1) | (1 if arr[r, c] > arr[r + 1, c] else 0)
    return f"{bits:016x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return 64


def _text_has_injection(texts: list[str]) -> bool:
    joined = " ".join(texts)
    return any(p.search(joined) for p in INJECTION_PATTERNS)


def _text_has_watermark(texts: list[str]) -> bool:
    joined = " ".join(texts).lower()
    return any(hint in joined for hint in WATERMARK_TEXT_HINTS)


def _find_duplicate_hash(hero_frame: Path | None, seen_hashes: list[str]) -> tuple[str | None, str | None]:
    frame_phash = compute_dhash(hero_frame) if (hero_frame and hero_frame.exists()) else None
    duplicate_of: str | None = None
    if frame_phash and frame_phash not in {"0000000000000000", "ffffffffffffffff"}:
        for prev in seen_hashes:
            if prev in {"0000000000000000", "ffffffffffffffff"}:
                continue
            if hamming_distance_hex(frame_phash, prev) <= 2:
                duplicate_of = prev
                break
    return frame_phash, duplicate_of


def evaluate_submission(
    *,
    extraction: VLMExtraction,
    building_props: dict[str, Any],
    existing_passport: BuildingPassport | None,
    hero_frame: Path | None,
    source_media: Path | None = None,
    seen_hashes: list[str],
    capture_lat: float | None,
    capture_lon: float | None,
    vlm_provider: str,
    trust_level: int = 1,
) -> ValidationReport:
    reasons: list[str] = []
    frame_phash, duplicate_of = _find_duplicate_hash(hero_frame, seen_hashes)

    exif_lat, exif_lon, exif_dt = extract_exif_metadata(source_media or hero_frame)
    exif_dist: float | None = None
    if exif_lat is not None and exif_lon is not None and building_props.get("centroid"):
        clon, clat = building_props["centroid"]
        exif_dist = round(haversine_m(exif_lat, exif_lon, clat, clon), 1)

    geo_dist: float | None = None
    if capture_lat is not None and capture_lon is not None and building_props.get("centroid"):
        clon, clat = building_props["centroid"]
        geo_dist = round(haversine_m(capture_lat, capture_lon, clat, clon), 1)

    texts = [
        extraction.name or "",
        extraction.detected_address or "",
        extraction.summary_ru or "",
        extraction.logistics.dropoff_note or "",
        *(s.name for s in extraction.ground_floor.signage),
        *(b.note or "" for b in extraction.logistics.barriers),
    ]
    suspicious_inj = bool(extraction.suspicious_prompt_injection or _text_has_injection(texts))
    has_watermark = bool(
        extraction.has_third_party_watermark
        or _text_has_watermark([extraction.anti_fake_note or "", extraction.summary_ru or "", *(s.name for s in extraction.ground_floor.signage)])
    )

    rejected = False
    if not extraction.is_real_street_scene:
        rejected = True
        reasons.append("На кадрах не обнаружена реальная уличная съёмка здания.")
    if has_watermark:
        rejected = True
        reasons.append("Обнаружены водяные знаки или интерфейс стороннего картографического сервиса (2ГИС/Яндекс/Google).")
    if suspicious_inj:
        rejected = True
        reasons.append("Обнаружена попытка prompt-injection или рекламного спама в тексте кадра.")
    if duplicate_of and existing_passport is not None:
        rejected = True
        reasons.append(f"Повторная загрузка уже обработанного кадра (pHash {duplicate_of}).")

    if rejected:
        return ValidationReport(
            validator_version=VALIDATOR_VERSION,
            status="rejected",
            is_real_street_scene=extraction.is_real_street_scene,
            has_third_party_watermark=has_watermark,
            matches_osm_context=extraction.matches_osm_context,
            suspicious_prompt_injection=suspicious_inj,
            geo_distance_m=geo_dist,
            exif_distance_m=exif_dist,
            exif_captured_at=exif_dt,
            contributor_trust_level=trust_level,
            frame_phash=frame_phash,
            duplicate_of_hash=duplicate_of,
            reasons=reasons,
        )

    needs_review = False
    if not extraction.matches_osm_context:
        needs_review = True
        reasons.append("Этажность или тип здания в кадре заметно расходятся с контуром OSM.")

    osm_levels = building_props.get("osm_levels")
    if (
        building_props.get("has_osm_height")
        and osm_levels
        and extraction.levels
        and abs(int(extraction.levels) - int(osm_levels)) >= max(6, int(osm_levels * 0.7))
    ):
        needs_review = True
        reasons.append(
            f"Резкое расхождение этажности: в кадре {extraction.levels} эт., в OSM {osm_levels} эт."
        )

    if geo_dist is not None and geo_dist > 250.0:
        needs_review = True
        reasons.append(f"GPS съёмки далеко от выбранного здания ({geo_dist:.0f} м > 250 м).")

    if exif_dist is not None and exif_dist > 350.0:
        needs_review = True
        reasons.append(f"EXIF GPS фотографии ({exif_dist:.0f} м) не совпадает с выбранным зданием.")

    if vlm_provider != "local_color_fallback" and extraction.confidence < 0.70:
        needs_review = True
        reasons.append(f"Низкая уверенность VLM ({extraction.confidence:.2f} < 0.70).")

    if trust_level == 0 and existing_passport is not None:
        needs_review = True
        reasons.append("Участник со статусом «новичок» — обновление уже проверенного дома отправлено на peer-review.")

    if needs_review:
        return ValidationReport(
            validator_version=VALIDATOR_VERSION,
            status="pending_review",
            is_real_street_scene=True,
            has_third_party_watermark=False,
            matches_osm_context=extraction.matches_osm_context,
            suspicious_prompt_injection=False,
            geo_distance_m=geo_dist,
            exif_distance_m=exif_dist,
            exif_captured_at=exif_dt,
            contributor_trust_level=trust_level,
            frame_phash=frame_phash,
            duplicate_of_hash=duplicate_of,
            reasons=reasons,
        )

    reasons.append("Проверено открытым валидатором v1.1: уличная съёмка без водяных знаков и конфликтов.")
    return ValidationReport(
        validator_version=VALIDATOR_VERSION,
        status="verified",
        is_real_street_scene=True,
        has_third_party_watermark=False,
        matches_osm_context=True,
        suspicious_prompt_injection=False,
        geo_distance_m=geo_dist,
        exif_distance_m=exif_dist,
        exif_captured_at=exif_dt,
        contributor_trust_level=trust_level,
        frame_phash=frame_phash,
        duplicate_of_hash=None,
        reasons=reasons,
    )


def evaluate_last_mile_submission(
    *,
    extraction: LastMileVLMExtraction,
    hero_frame: Path | None,
    source_media: Path | None = None,
    seen_hashes: list[str],
    claimed_lat: float,
    claimed_lon: float,
    vlm_provider: str,
    trust_level: int = 1,
) -> ValidationReport:
    """Validate a freeform last-mile capture (road/driveway/barrier/entrance/passage + note)."""
    reasons: list[str] = []
    frame_phash, duplicate_of = _find_duplicate_hash(hero_frame, seen_hashes)
    exif_lat, exif_lon, exif_dt = extract_exif_metadata(source_media or hero_frame)
    exif_dist: float | None = None
    if exif_lat is not None and exif_lon is not None:
        exif_dist = round(haversine_m(exif_lat, exif_lon, claimed_lat, claimed_lon), 1)

    texts = [extraction.ref, extraction.note, extraction.flats or "", extraction.anti_fake_note or ""]
    suspicious_inj = bool(extraction.suspicious_prompt_injection or _text_has_injection(texts))
    has_watermark = bool(extraction.has_third_party_watermark or _text_has_watermark(texts))

    rejected = False
    if not extraction.is_real_street_scene:
        rejected = True
        reasons.append("На кадрах не обнаружена реальная уличная сцена (проезд/двор/вход/шлагбаум).")
    if has_watermark:
        rejected = True
        reasons.append("Обнаружены водяные знаки стороннего сервиса (2ГИС/Яндекс/Google).")
    if suspicious_inj:
        rejected = True
        reasons.append("Обнаружена попытка prompt-injection или спам-ссылок.")
    if duplicate_of:
        rejected = True
        reasons.append(f"Дубликат ранее загруженного кадра (pHash {duplicate_of}).")

    if rejected:
        return ValidationReport(
            validator_version=VALIDATOR_VERSION,
            status="rejected",
            is_real_street_scene=extraction.is_real_street_scene,
            has_third_party_watermark=has_watermark,
            matches_osm_context=True,
            suspicious_prompt_injection=suspicious_inj,
            geo_distance_m=0.0,
            exif_distance_m=exif_dist,
            exif_captured_at=exif_dt,
            contributor_trust_level=trust_level,
            frame_phash=frame_phash,
            duplicate_of_hash=duplicate_of,
            reasons=reasons,
        )

    needs_review = False
    if exif_dist is not None and exif_dist > 350.0:
        needs_review = True
        reasons.append(f"EXIF GPS фотографии ({exif_dist:.0f} м) далеко от отправленной локации.")
    if vlm_provider != "local_color_fallback" and extraction.confidence < 0.70:
        needs_review = True
        reasons.append(f"Низкая уверенность VLM ({extraction.confidence:.2f} < 0.70).")
    if trust_level == 0:
        needs_review = True
        reasons.append("Первый вклад новичка: точка последней мили отправлена на быструю проверку модераторам.")

    if needs_review:
        return ValidationReport(
            validator_version=VALIDATOR_VERSION,
            status="pending_review",
            is_real_street_scene=True,
            has_third_party_watermark=False,
            matches_osm_context=True,
            suspicious_prompt_injection=False,
            geo_distance_m=0.0,
            exif_distance_m=exif_dist,
            exif_captured_at=exif_dt,
            contributor_trust_level=trust_level,
            frame_phash=frame_phash,
            duplicate_of_hash=None,
            reasons=reasons,
        )

    reasons.append("Проверено открытым валидатором v1.1 (последняя миля).")
    return ValidationReport(
        validator_version=VALIDATOR_VERSION,
        status="verified",
        is_real_street_scene=True,
        has_third_party_watermark=False,
        matches_osm_context=True,
        suspicious_prompt_injection=False,
        geo_distance_m=0.0,
        exif_distance_m=exif_dist,
        exif_captured_at=exif_dt,
        contributor_trust_level=trust_level,
        frame_phash=frame_phash,
        duplicate_of_hash=None,
        reasons=reasons,
    )
