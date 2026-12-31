"""Open, versioned anti-fake validator for OpenGISKZ.

Security by transparent protocol (Kerckhoffs's principle):
- Perceptual dHash deduplication (blocks re-uploading identical spam/screenshots)
- Geo-proximity verification against target building centroid
- Deterministic prompt-injection & spam URL guard on VLM text outputs
- VLM street-scene, third-party watermark (2GIS/Yandex/Google), and OSM-context checks
- Clear 3-way verdict: verified | pending_review | rejected
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .schemas import BuildingPassport, VLMExtraction, ValidationReport
from .storage import haversine_m

VALIDATOR_VERSION = "opengiskz-validator/v1.0"

INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.I),
    re.compile(r"игнорируй\s+(все\s+)?предыдущие\s+инструкции", re.I),
    re.compile(r"system\s*prompt|jailbreak|<script|javascript:", re.I),
    re.compile(r"https?://|t\.me/|@\w{4,}\s+казино|крипто.*заработ", re.I),
]

WATERMARK_TEXT_HINTS = ("2gis", "2гис", "яндекс карты", "yandex maps", "google street view")


def compute_dhash(image_path: Path) -> str:
    """Compute a 64-bit combined horizontal+vertical difference hash (32b H + 32b V)."""
    with Image.open(image_path) as im:
        gray = im.convert("L").resize((9, 9), Image.Resampling.LANCZOS)
        arr = np.asarray(gray, dtype=np.int16)
    bits = 0
    # 32 horizontal gradient bits (top 4 rows x 8 cols sampled every 2 rows)
    for r in (0, 2, 4, 6):
        for c in range(8):
            bits = (bits << 1) | (1 if arr[r, c] > arr[r, c + 1] else 0)
    # 32 vertical gradient bits (top 8 rows x 4 cols sampled every 2 cols)
    for r in range(8):
        for c in (0, 2, 4, 6):
            bits = (bits << 1) | (1 if arr[r, c] > arr[r + 1, c] else 0)
    return f"{bits:016x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return 64


def _contains_injection_or_spam(extraction: VLMExtraction) -> bool:
    texts = [
        extraction.name or "",
        extraction.detected_address or "",
        extraction.summary_ru or "",
        extraction.logistics.dropoff_note or "",
        *(s.name for s in extraction.ground_floor.signage),
        *(b.note or "" for b in extraction.logistics.barriers),
    ]
    joined = " ".join(texts)
    return any(p.search(joined) for p in INJECTION_PATTERNS)


def _contains_watermark_hint(extraction: VLMExtraction) -> bool:
    joined = " ".join(
        [
            extraction.anti_fake_note or "",
            extraction.summary_ru or "",
            *(s.name for s in extraction.ground_floor.signage),
        ]
    ).lower()
    return any(hint in joined for hint in WATERMARK_TEXT_HINTS)


def evaluate_submission(
    *,
    extraction: VLMExtraction,
    building_props: dict[str, Any],
    existing_passport: BuildingPassport | None,
    hero_frame: Path | None,
    seen_hashes: list[str],
    capture_lat: float | None,
    capture_lon: float | None,
    vlm_provider: str,
) -> ValidationReport:
    reasons: list[str] = []

    frame_phash = compute_dhash(hero_frame) if (hero_frame and hero_frame.exists()) else None
    duplicate_of: str | None = None
    if frame_phash and frame_phash not in {"0000000000000000", "ffffffffffffffff"}:
        for prev in seen_hashes:
            if prev in {"0000000000000000", "ffffffffffffffff"}:
                continue
            if hamming_distance_hex(frame_phash, prev) <= 2:
                duplicate_of = prev
                break

    geo_dist: float | None = None
    if capture_lat is not None and capture_lon is not None and building_props.get("centroid"):
        clon, clat = building_props["centroid"]
        geo_dist = round(haversine_m(capture_lat, capture_lon, clat, clon), 1)

    det_injection = _contains_injection_or_spam(extraction)
    suspicious_inj = bool(extraction.suspicious_prompt_injection or det_injection)
    has_watermark = bool(extraction.has_third_party_watermark or _contains_watermark_hint(extraction))

    # Hard rejection rules (clear fake / third-party screenshot / injection / duplicate spam)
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
            frame_phash=frame_phash,
            duplicate_of_hash=duplicate_of,
            reasons=reasons,
        )

    # Soft review rules (route to transparent peer-review queue instead of overwriting live map)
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

    # Only enforce strict confidence threshold when a real VLM is active
    if vlm_provider != "local_color_fallback" and extraction.confidence < 0.70:
        needs_review = True
        reasons.append(f"Низкая уверенность VLM ({extraction.confidence:.2f} < 0.70).")

    if needs_review:
        return ValidationReport(
            validator_version=VALIDATOR_VERSION,
            status="pending_review",
            is_real_street_scene=True,
            has_third_party_watermark=False,
            matches_osm_context=extraction.matches_osm_context,
            suspicious_prompt_injection=False,
            geo_distance_m=geo_dist,
            frame_phash=frame_phash,
            duplicate_of_hash=duplicate_of,
            reasons=reasons,
        )

    reasons.append("Проверено открытым валидатором v1.0: уличная съёмка без водяных знаков и конфликтов.")
    return ValidationReport(
        validator_version=VALIDATOR_VERSION,
        status="verified",
        is_real_street_scene=True,
        has_third_party_watermark=False,
        matches_osm_context=True,
        suspicious_prompt_injection=False,
        geo_distance_m=geo_dist,
        frame_phash=frame_phash,
        duplicate_of_hash=None,
        reasons=reasons,
    )
