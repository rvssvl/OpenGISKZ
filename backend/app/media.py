from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .schemas import BuildingPassport

try:
    import cv2  # type: ignore
except ImportError:  # pragma: no cover
    cv2 = None

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".3gp"}


def _sharpness_score(img_path: Path) -> float:
    if cv2 is not None:
        arr = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
        if arr is not None:
            return float(cv2.Laplacian(arr, cv2.CV_64F).var())
    with Image.open(img_path) as im:
        edges = im.convert("L").filter(ImageFilter.FIND_EDGES)
        return float(np.asarray(edges, dtype=np.float32).var())


def _normalize_image(src: Path, dst: Path, max_width: int = 1280) -> Path:
    with Image.open(src) as im:
        im = im.convert("RGB")
        if im.width > max_width:
            ratio = max_width / im.width
            im = im.resize((max_width, max(1, int(im.height * ratio))), Image.Resampling.LANCZOS)
        im.save(dst, format="JPEG", quality=88)
    return dst


def extract_sharp_frames(input_path: Path, out_dir: Path, max_frames: int = 5) -> list[Path]:
    """Extract up to `max_frames` sharpest distinct JPEG frames from a video or normalize a photo."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = input_path.suffix.lower()

    if ext in IMAGE_EXTS:
        out_file = out_dir / "frame_001.jpg"
        _normalize_image(input_path, out_file)
        return [out_file]

    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg не найден в системе — невозможно нарезать видео")

    # Probe duration for adaptive sampling rate
    duration = 10.0
    if shutil.which("ffprobe"):
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(input_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            try:
                duration = max(1.0, float(probe.stdout.strip()))
            except ValueError:
                duration = 10.0

    # Target ~12 candidate frames spread across the clip, then keep sharpest `max_frames`
    target_candidates = max(max_frames * 2, 10)
    fps = min(3.0, max(0.35, target_candidates / duration))
    raw_dir = out_dir / "_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "ffmpeg",
        "-y",
        "-t",
        "35",
        "-i",
        str(input_path),
        "-vf",
        f"fps={fps:.3f},scale='min(1280,iw)':-2",
        "-q:v",
        "3",
        str(raw_dir / "cand_%03d.jpg"),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=25, check=False)
    candidates = sorted(raw_dir.glob("cand_*.jpg"))

    if res.returncode != 0 or not candidates:
        # Fallback: grab first frame
        single = raw_dir / "cand_001.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(input_path), "-frames:v", "1", str(single)],
            capture_output=True,
            check=False,
        )
        candidates = sorted(raw_dir.glob("cand_*.jpg"))
        if not candidates:
            raise RuntimeError(f"ffmpeg не смог извлечь кадры из видео: {res.stderr[:300]}")

    # Partition timeline into `max_frames` buckets and pick the sharpest frame from each bucket
    selected: list[Path] = []
    if len(candidates) <= max_frames:
        chosen = candidates
    else:
        chosen = []
        bucket_size = len(candidates) / max_frames
        for i in range(max_frames):
            start = int(i * bucket_size)
            end = max(start + 1, int((i + 1) * bucket_size))
            bucket = candidates[start:end]
            best = max(bucket, key=_sharpness_score)
            chosen.append(best)

    for idx, src in enumerate(chosen, start=1):
        dst = out_dir / f"frame_{idx:03d}.jpg"
        shutil.copy2(src, dst)
        selected.append(dst)

    shutil.rmtree(raw_dir, ignore_errors=True)
    return selected


def blur_privacy_regions(frame_paths: list[Path]) -> int:
    """Blur detected faces and potential license plates in-place on extracted frames."""
    if cv2 is None:
        return 0

    cascade_dir = getattr(cv2.data, "haarcascades", "")
    face_xml = Path(cascade_dir) / "haarcascade_frontalface_default.xml"
    plate_xml = Path(cascade_dir) / "haarcascade_russian_plate_number.xml"

    face_cascade = cv2.CascadeClassifier(str(face_xml)) if face_xml.exists() else None
    plate_cascade = cv2.CascadeClassifier(str(plate_xml)) if plate_xml.exists() else None

    total_blurred = 0
    for path in frame_paths:
        img = cv2.imread(str(path))
        if img is None:
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        h, w = img.shape[:2]
        regions: list[tuple[int, int, int, int]] = []

        if face_cascade is not None and not face_cascade.empty():
            faces = face_cascade.detectMultiScale(gray, scaleFactor=1.12, minNeighbors=4, minSize=(24, 24))
            for x, y, rw, rh in faces:
                regions.append((int(x), int(y), int(rw), int(rh)))

        if plate_cascade is not None and not plate_cascade.empty():
            # Focus plate detection on lower 55% of frame where cars appear
            y_offset = int(h * 0.45)
            roi_gray = gray[y_offset:, :]
            plates = plate_cascade.detectMultiScale(roi_gray, scaleFactor=1.1, minNeighbors=4, minSize=(40, 14))
            for x, y, rw, rh in plates:
                regions.append((int(x), int(y + y_offset), int(rw), int(rh)))

        if regions:
            for x, y, rw, rh in regions:
                pad_x = int(rw * 0.12)
                pad_y = int(rh * 0.12)
                x1, y1 = max(0, x - pad_x), max(0, y - pad_y)
                x2, y2 = min(w, x + rw + pad_x), min(h, y + rh + pad_y)
                roi = img[y1:y2, x1:x2]
                if roi.size > 0:
                    k = max(21, (min(rw, rh) // 2) | 1)
                    img[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (k, k), 0)
                    total_blurred += 1
            cv2.imwrite(str(path), img, [int(cv2.IMWRITE_JPEG_QUALITY), 88])

    return total_blurred


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int] = (180, 180, 180)) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return fallback
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return fallback


def _shade(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(c * factor))) for c in rgb)  # type: ignore[return-value]


def _draw_iso_building(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    levels: int,
    primary_rgb: tuple[int, int, int],
    accent_rgb: tuple[int, int, int],
    ground_rgb: tuple[int, int, int],
    roof_rgb: tuple[int, int, int],
    detailed: bool,
) -> None:
    x1, y1, x2, y2 = box
    cx = (x1 + x2) // 2
    base_y = y2 - 36
    bldg_w = min(150, (x2 - x1) // 3)
    bldg_h = max(120, min(y2 - y1 - 110, 80 + levels * 16))
    top_y = base_y - bldg_h
    skew = 44

    # Left face (lit)
    left_poly = [(cx - bldg_w, base_y - skew), (cx, base_y), (cx, top_y), (cx - bldg_w, top_y - skew)]
    # Right face (shaded)
    right_poly = [(cx, base_y), (cx + bldg_w, base_y - skew), (cx + bldg_w, top_y - skew), (cx, top_y)]
    # Roof
    roof_poly = [
        (cx - bldg_w, top_y - skew),
        (cx, top_y),
        (cx + bldg_w, top_y - skew),
        (cx, top_y - 2 * skew),
    ]

    draw.polygon(left_poly, fill=primary_rgb, outline=_shade(primary_rgb, 0.72))
    draw.polygon(right_poly, fill=_shade(primary_rgb, 0.78), outline=_shade(primary_rgb, 0.6))
    draw.polygon(roof_poly, fill=roof_rgb, outline=_shade(roof_rgb, 0.75))

    if not detailed:
        return

    # Ground floor plinth
    gf_h = max(28, int(bldg_h * 0.17))
    gf_left = [
        (cx - bldg_w, base_y - skew),
        (cx, base_y),
        (cx, base_y - gf_h),
        (cx - bldg_w, base_y - gf_h - skew),
    ]
    gf_right = [
        (cx, base_y),
        (cx + bldg_w, base_y - skew),
        (cx + bldg_w, base_y - gf_h - skew),
        (cx, base_y - gf_h),
    ]
    draw.polygon(gf_left, fill=ground_rgb)
    draw.polygon(gf_right, fill=_shade(ground_rgb, 0.8))

    # Procedural window rows along both faces
    rows = max(3, min(14, levels))
    cols = 4
    usable_h = bldg_h - gf_h - 14
    win_color_l = (210, 232, 248)
    win_color_r = (156, 186, 212)

    for r in range(rows):
        fy0 = base_y - gf_h - 10 - int((r + 0.82) * usable_h / rows)
        fy1 = base_y - gf_h - 10 - int((r + 0.18) * usable_h / rows)
        for c in range(cols):
            t0 = (c + 0.16) / cols
            t1 = (c + 0.82) / cols
            # Left face window quad
            lx0 = int(cx - bldg_w * (1 - t0))
            lx1 = int(cx - bldg_w * (1 - t1))
            sy0 = int(skew * (1 - t0))
            sy1 = int(skew * (1 - t1))
            draw.polygon(
                [(lx0, fy0 - sy0), (lx1, fy0 - sy1), (lx1, fy1 - sy1), (lx0, fy1 - sy0)],
                fill=win_color_l if (r + c) % 3 else accent_rgb,
            )
            # Right face window quad
            rx0 = int(cx + bldg_w * t0)
            rx1 = int(cx + bldg_w * t1)
            ry0 = int(skew * t0)
            ry1 = int(skew * t1)
            draw.polygon(
                [(rx0, fy0 - ry0), (rx1, fy0 - ry1), (rx1, fy1 - ry1), (rx0, fy1 - ry0)],
                fill=win_color_r,
            )


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    pad_x: int = 20,
    pad_y: int = 10,
) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x2 = x + tw + pad_x * 2
    y2 = y + th + pad_y * 2
    draw.rounded_rectangle((x, y, x2, y2), radius=(y2 - y) // 2, fill=bg)
    draw.text((x + pad_x - bbox[0], y + pad_y - bbox[1]), text, fill=fg, font=font)
    return x2


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    out = text
    while len(out) > 4 and draw.textlength(out + "…", font=font) > max_width:
        out = out[:-1]
    return out.rstrip() + "…"


def generate_before_after_card(
    passport: BuildingPassport,
    building_props: dict[str, Any],
    preview_frame: Path | None,
    out_path: Path,
) -> Path:
    """Render a 1080x1350 shareable PNG card comparing OSM grey box vs OpenGISKZ 3D passport."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 1080, 1350
    img = Image.new("RGB", (w, h), (13, 18, 28))
    draw = ImageDraw.Draw(img)

    f_tag = _load_font(22, bold=True)
    f_title = _load_font(38, bold=True)
    f_sub = _load_font(24, bold=False)
    f_badge = _load_font(22, bold=True)
    f_body = _load_font(23, bold=False)
    f_small = _load_font(20, bold=False)

    # Top brand header (auto-sized pills)
    _draw_pill(draw, 48, 40, "OpenGISKZ · АСТАНА", f_tag, (16, 185, 129), (10, 16, 24))
    rhs_label = "БЫЛО  →  СТАЛО"
    rhs_w = draw.textlength(rhs_label, font=f_tag)
    draw.text((w - 48 - rhs_w, 50), rhs_label, fill=(148, 163, 184), font=f_tag)

    title = passport.name or building_props.get("name") or building_props.get("address") or passport.osm_id
    subtitle = building_props.get("address") or passport.meta.detected_address or f"OSM {passport.osm_id}"
    draw.text((48, 114), _fit_text(draw, str(title), f_title, w - 96), fill=(248, 250, 252), font=f_title)
    draw.text((48, 168), _fit_text(draw, str(subtitle), f_sub, w - 96), fill=(148, 163, 184), font=f_sub)

    # Left panel: BEFORE (OSM grey box)
    left_box = (48, 228, 524, 796)
    draw.rounded_rectangle(left_box, radius=24, fill=(26, 33, 46), outline=(51, 65, 85), width=2)
    _draw_pill(draw, 70, 250, "ДО · OSM", f_badge, (51, 65, 85), (203, 213, 225), pad_x=16, pad_y=8)

    osm_levels = int(building_props.get("osm_levels") or 5)
    _draw_iso_building(
        draw,
        (72, 315, 500, 725),
        levels=osm_levels,
        primary_rgb=(108, 119, 136),
        accent_rgb=(85, 96, 112),
        ground_rgb=(90, 100, 116),
        roof_rgb=(126, 138, 156),
        detailed=False,
    )
    draw.text((74, 738), "Фасад: нет данных • Подъезды: ?", fill=(148, 163, 184), font=f_small)

    # Right panel: AFTER (OpenGISKZ 3D parametric)
    right_box = (556, 228, 1032, 796)
    draw.rounded_rectangle(right_box, radius=24, fill=(18, 36, 52), outline=(16, 185, 129), width=3)
    _draw_pill(draw, 578, 250, "ПОСЛЕ · OpenGISKZ 3D", f_badge, (16, 185, 129), (9, 18, 26), pad_x=16, pad_y=8)

    _draw_iso_building(
        draw,
        (580, 315, 1008, 725),
        levels=passport.levels,
        primary_rgb=_hex_to_rgb(passport.facade.primary_color, (214, 198, 174)),
        accent_rgb=_hex_to_rgb(passport.facade.accent_color, (90, 114, 138)),
        ground_rgb=_hex_to_rgb(passport.ground_floor.color, (51, 65, 85)),
        roof_rgb=_hex_to_rgb(passport.facade.roof_color, (71, 85, 105)),
        detailed=True,
    )
    after_caption = _fit_text(
        draw,
        f"{passport.levels} эт. • {passport.facade.material} • {passport.facade.primary_color}",
        f_small,
        420,
    )
    draw.text((582, 738), after_caption, fill=(167, 243, 208), font=f_small)

    # Bottom section: Real blurred photo (if available) + extracted passport metadata
    info_box = (48, 826, 1032, 1230)
    draw.rounded_rectangle(info_box, radius=24, fill=(21, 29, 43), outline=(51, 65, 85), width=2)

    has_photo = False
    if preview_frame and preview_frame.exists():
        try:
            with Image.open(preview_frame) as pf:
                pf = pf.convert("RGB")
                pw, ph = 330, 336
                scale = max(pw / pf.width, ph / pf.height)
                resized = pf.resize((int(pf.width * scale), int(pf.height * scale)), Image.Resampling.LANCZOS)
                left = (resized.width - pw) // 2
                top = (resized.height - ph) // 2
                cropped = resized.crop((left, top, left + pw, top + ph))
                img.paste(cropped, (78, 860))
                draw.rounded_rectangle((78, 860, 78 + pw, 860 + ph), radius=12, outline=(71, 85, 105), width=2)
                has_photo = True
        except Exception:
            has_photo = False

    tx = 440 if has_photo else 84
    text_max_w = (1000 - tx)
    draw.text((tx, 860), "Извлечённый JSON-паспорт дома:", fill=(248, 250, 252), font=f_badge)

    entrances_str = (
        ", ".join(f"П{e.number}" for e in passport.logistics.entrances[:6])
        if passport.logistics.entrances
        else "уточняются"
    )
    signage_str = (
        ", ".join(s.name for s in passport.ground_floor.signage[:4])
        if passport.ground_floor.signage
        else ("Коммерческий 1-й этаж" if passport.ground_floor.has_commercial else "Жилой / без вывесок")
    )

    rows = [
        f"Этажность: {passport.levels} эт. (~{passport.height_m:.0f} м)",
        f"Фасад: {passport.facade.material} ({passport.facade.window_style})",
        f"Подъезды: {entrances_str}",
        f"1-й этаж: {signage_str}",
        f"Источник: {passport.meta.contributor}",
    ]
    y_cursor = 914
    for line in rows:
        draw.text((tx, y_cursor), _fit_text(draw, line, f_body, text_max_w), fill=(203, 213, 225), font=f_body)
        y_cursor += 46

    # Color swatches
    swatches = [
        ("Фасад", passport.facade.primary_color),
        ("Акцент", passport.facade.accent_color),
        ("1-й эт.", passport.ground_floor.color),
    ]
    sx = tx
    for label, hx in swatches:
        draw.rounded_rectangle((sx, 1158, sx + 36, 1194), radius=8, fill=_hex_to_rgb(hx), outline=(226, 232, 240))
        draw.text((sx + 46, 1165), label, fill=(148, 163, 184), font=f_small)
        sx += 174

    # Footer CTA (centered cleanly)
    footer_text = "Оцифруй свой дом/ЖК за 15 сек  •  OpenGISKZ · Открытая 3D-карта Астаны"
    fw = draw.textlength(footer_text, font=f_small)
    draw.text(((w - fw) / 2, 1274), footer_text, fill=(148, 163, 184), font=f_small)

    img.save(out_path, format="PNG")
    return out_path
