import type maplibregl from "maplibre-gl";
import type { BuildingFeature, BuildingsGeoJSON, FacadeSpec } from "./types";

const registeredPatterns = new Set<string>();

export function clearRegisteredPatterns(): void {
  registeredPatterns.clear();
}

function sanitizeKey(v: string): string {
  return v.replace(/[^a-zA-Z0-9_-]/g, "");
}

export function patternIdForFeature(f: BuildingFeature): string {
  const p = f.properties;
  return [
    "fac",
    sanitizeKey(p.facade_material),
    sanitizeKey(p.window_style),
    sanitizeKey(p.facade_color),
    sanitizeKey(p.facade_accent),
    p.balconies ? "b1" : "b0",
  ].join("_");
}

function drawFacadeTile(
  material: FacadeSpec["material"],
  windowStyle: FacadeSpec["window_style"],
  primary: string,
  accent: string,
  balconies: boolean
): ImageData {
  const size = 128;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d")!;

  // Base wall color
  ctx.fillStyle = primary;
  ctx.fillRect(0, 0, size, size);

  // Subtle architectural material texture
  if (material === "brick") {
    ctx.strokeStyle = "rgba(0,0,0,0.12)";
    ctx.lineWidth = 1;
    for (let y = 0; y < size; y += 8) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(size, y);
      ctx.stroke();
    }
  } else if (material === "ventilated_panel" || material === "stone") {
    ctx.strokeStyle = "rgba(255,255,255,0.14)";
    ctx.lineWidth = 1;
    for (let i = 0; i < size; i += 32) {
      ctx.beginPath();
      ctx.moveTo(i, 0);
      ctx.lineTo(i, size);
      ctx.moveTo(0, i);
      ctx.lineTo(size, i);
      ctx.stroke();
    }
  } else if (material === "glass_curtain") {
    const grad = ctx.createLinearGradient(0, 0, size, size);
    grad.addColorStop(0, "rgba(255,255,255,0.22)");
    grad.addColorStop(0.48, "rgba(180,220,255,0.06)");
    grad.addColorStop(0.52, "rgba(15,23,42,0.16)");
    grad.addColorStop(1, "rgba(255,255,255,0.14)");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, size, size);
  }

  // Floor slab / spandrel accent lines
  const rows = 4;
  const rowH = size / rows;

  for (let r = 0; r < rows; r++) {
    const y0 = r * rowH;

    // Horizontal architectural spandrel band
    ctx.fillStyle = accent;
    ctx.globalAlpha = material === "glass_curtain" ? 0.55 : 0.32;
    ctx.fillRect(0, y0, size, 4);
    ctx.globalAlpha = 1;

    if (windowStyle === "ribbon" || windowStyle === "panoramic") {
      // Wide continuous glazing strip
      const winY = y0 + 6;
      const winH = windowStyle === "panoramic" ? rowH - 10 : rowH - 13;
      const grad = ctx.createLinearGradient(0, winY, 0, winY + winH);
      grad.addColorStop(0, "#1d3557");
      grad.addColorStop(0.5, "#3b6e9c");
      grad.addColorStop(1, "#0f2035");
      ctx.fillStyle = grad;
      ctx.fillRect(4, winY, size - 8, winH);

      // Vertical mullions
      ctx.fillStyle = accent;
      for (let x = 24; x < size; x += 24) {
        ctx.fillRect(x, winY, 2, winH);
      }
      // Subtle lit interior cells
      ctx.fillStyle = "rgba(254, 240, 199, 0.35)";
      const litCol = (r * 3 + 1) % 4;
      ctx.fillRect(litCol * 24 + 28, winY + 2, 18, winH - 4);
    } else {
      // Individual windows / loggias
      const cols = 4;
      const colW = size / cols;
      for (let c = 0; c < cols; c++) {
        const wx = c * colW + 5;
        const wy = y0 + 7;
        const ww = colW - 10;
        const wh = rowH - 12;

        // Window recess / glass
        const isLit = (r * 5 + c * 3) % 7 === 0;
        ctx.fillStyle = isLit ? "#FDE68A" : "#1E3A5F";
        ctx.fillRect(wx, wy, ww, wh);

        // Glass sheen
        ctx.fillStyle = "rgba(186, 230, 253, 0.28)";
        ctx.fillRect(wx, wy, ww * 0.45, wh);

        // Window frame
        ctx.strokeStyle = accent;
        ctx.lineWidth = 1.5;
        ctx.strokeRect(wx, wy, ww, wh);

        // Balcony / loggia parapet
        if (balconies || windowStyle === "loggia") {
          ctx.fillStyle = accent;
          ctx.fillRect(wx - 1, wy + wh - 6, ww + 2, 6);
        }
      }
    }
  }

  return ctx.getImageData(0, 0, size, size);
}

/**
 * Registers dynamic procedural facade textures for every digitized building and
 * assigns `facade_pattern` onto the feature properties for MapLibre rendering.
 */
export function prepareProceduralBuildings(
  map: maplibregl.Map,
  fc: BuildingsGeoJSON
): BuildingsGeoJSON {
  for (const feat of fc.features) {
    if (!feat.properties.is_digitized) continue;
    const pid = patternIdForFeature(feat);
    feat.properties.facade_pattern = pid;

    if (!registeredPatterns.has(pid) && !map.hasImage(pid)) {
      const imgData = drawFacadeTile(
        feat.properties.facade_material,
        feat.properties.window_style,
        feat.properties.facade_color,
        feat.properties.facade_accent,
        feat.properties.balconies
      );
      map.addImage(pid, imgData, { pixelRatio: 2 });
      registeredPatterns.add(pid);
    }
  }
  return fc;
}
