#!/usr/bin/env python3
"""Fetch OpenStreetMap data for Astana Left Bank 2x2 km showcase bbox.

BBox (from docs/PLAN.md): 51.119..51.137, 71.416..71.445
Outputs GeoJSON files into data/:
  - astana_left_bank_buildings.geojson
  - astana_left_bank_entrances.geojson
  - astana_left_bank_barriers.geojson
  - astana_left_bank_pois.geojson
"""

from __future__ import annotations

import json
import math
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

BBOX = (51.119, 71.416, 51.137, 71.445)  # south, west, north, east
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


def parse_height(tags: dict[str, Any]) -> tuple[float, int | None, bool]:
    """Return (estimated_height_m, levels_or_none, has_explicit_height)."""
    raw_h = tags.get("height") or tags.get("building:height")
    raw_lvl = tags.get("building:levels")
    levels: int | None = None
    if raw_lvl is not None:
        try:
            levels = max(1, int(round(float(str(raw_lvl).replace(",", ".").split()[0]))))
        except (ValueError, IndexError):
            levels = None

    if raw_h is not None:
        try:
            cleaned = str(raw_h).lower().replace("m", "").replace(",", ".").strip().split()[0]
            h = float(cleaned)
            if h > 1.5:
                return round(h, 1), levels or max(1, round(h / 3.2)), True
        except (ValueError, IndexError):
            pass

    if levels is not None:
        return round(levels * 3.2 + 1.2, 1), levels, True

    # Fallback heuristic by building type
    btype = tags.get("building", "yes")
    if btype in {"apartments", "residential"}:
        return 28.0, 9, False
    if btype in {"commercial", "office", "public", "government", "hotel"}:
        return 18.0, 5, False
    if btype in {"kiosk", "garage", "garages", "shed", "roof", "service"}:
        return 4.0, 1, False
    return 12.0, 4, False


def polygon_centroid(ring: list[list[float]]) -> tuple[float, float]:
    if not ring:
        return 71.4305, 51.128
    pts = ring[:-1] if len(ring) > 1 and ring[0] == ring[-1] else ring
    lon = sum(p[0] for p in pts) / len(pts)
    lat = sum(p[1] for p in pts) / len(pts)
    return round(lon, 6), round(lat, 6)


def fetch_overpass(query: str) -> dict[str, Any]:
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_err: Exception | None = None
    for url in OVERPASS_URLS:
        for attempt in range(2):
            try:
                req = urllib.request.Request(
                    url,
                    data=data,
                    headers={"User-Agent": "OpenGISKZ-MVP/0.1 (Astana open 3D map)"},
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except Exception as exc:
                last_err = exc
                print(f"[warn] {url} attempt {attempt + 1} failed: {exc}", file=sys.stderr)
                time.sleep(2)
    raise RuntimeError(f"All Overpass endpoints failed: {last_err}")


def stitch_way_rings(members: list[dict[str, Any]]) -> list[list[list[float]]]:
    """Stitch outer relation way geometries into closed rings."""
    segments: list[list[list[float]]] = []
    for m in members:
        if m.get("role", "outer") not in ("outer", ""):
            continue
        geom = m.get("geometry")
        if not geom:
            continue
        coords = [[round(pt["lon"], 6), round(pt["lat"], 6)] for pt in geom]
        if len(coords) >= 2:
            segments.append(coords)

    rings: list[list[list[float]]] = []
    while segments:
        ring = list(segments.pop(0))
        changed = True
        while changed and ring[0] != ring[-1]:
            changed = False
            for idx, seg in enumerate(segments):
                if seg[0] == ring[-1]:
                    ring.extend(seg[1:])
                    segments.pop(idx)
                    changed = True
                    break
                if seg[-1] == ring[-1]:
                    ring.extend(list(reversed(seg[:-1])))
                    segments.pop(idx)
                    changed = True
                    break
                if seg[-1] == ring[0]:
                    ring = seg[:-1] + ring
                    segments.pop(idx)
                    changed = True
                    break
                if seg[0] == ring[0]:
                    ring = list(reversed(seg[1:])) + ring
                    segments.pop(idx)
                    changed = True
                    break
        if len(ring) >= 3:
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            rings.append(ring)
    return rings


def build_address(tags: dict[str, Any]) -> str:
    street = tags.get("addr:street") or tags.get("addr:place") or ""
    num = tags.get("addr:housenumber") or ""
    if street and num:
        return f"{street}, {num}"
    return num or street


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    s, w, n, e = BBOX
    query = f"""
    [out:json][timeout:60];
    (
      way["building"]({s},{w},{n},{e});
      relation["building"]({s},{w},{n},{e});
      way["highway"~"service|living_street|residential|unclassified|footway|pedestrian|path|steps"]({s},{w},{n},{e});
      node["entrance"]({s},{w},{n},{e});
      node["barrier"]({s},{w},{n},{e});
      node["shop"]({s},{w},{n},{e});
      node["amenity"~"cafe|restaurant|fast_food|bank|pharmacy|clinic|atm|bar|coffee"]({s},{w},{n},{e});
    );
    out body geom;
    """
    print(f"Fetching OSM data for Astana Left Bank bbox {BBOX}...")
    raw = fetch_overpass(query)
    elements = raw.get("elements", [])
    print(f"Received {len(elements)} raw OSM elements")

    buildings: list[dict[str, Any]] = []
    entrances: list[dict[str, Any]] = []
    barriers: list[dict[str, Any]] = []
    pois: list[dict[str, Any]] = []
    ways: list[dict[str, Any]] = []

    seen_buildings: set[str] = set()
    seen_ways: set[str] = set()

    for el in elements:
        etype = el.get("type")
        eid = el.get("id")
        tags = el.get("tags") or {}

        if etype == "node":
            lon = round(float(el["lon"]), 6)
            lat = round(float(el["lat"]), 6)
            geom = {"type": "Point", "coordinates": [lon, lat]}
            if "entrance" in tags:
                entrances.append({
                    "type": "Feature",
                    "id": f"node/{eid}",
                    "geometry": geom,
                    "properties": {
                        "osm_id": f"node/{eid}",
                        "entrance": tags.get("entrance", "yes"),
                        "ref": tags.get("ref") or tags.get("addr:flats") or "",
                        "access": tags.get("access", ""),
                    },
                })
            if "barrier" in tags:
                barriers.append({
                    "type": "Feature",
                    "id": f"node/{eid}",
                    "geometry": geom,
                    "properties": {
                        "osm_id": f"node/{eid}",
                        "barrier": tags.get("barrier", "yes"),
                        "access": tags.get("access", ""),
                        "name": tags.get("name", ""),
                    },
                })
            if "shop" in tags or "amenity" in tags:
                category = tags.get("shop") or tags.get("amenity") or "poi"
                name = tags.get("name") or tags.get("name:ru") or tags.get("brand") or category
                pois.append({
                    "type": "Feature",
                    "id": f"node/{eid}",
                    "geometry": geom,
                    "properties": {
                        "osm_id": f"node/{eid}",
                        "name": name,
                        "category": category,
                        "opening_hours": tags.get("opening_hours", ""),
                    },
                })
            continue

        if etype == "way" and "highway" in tags and "building" not in tags:
            osm_id = f"way/{eid}"
            if osm_id in seen_ways:
                continue
            geom_pts = el.get("geometry") or []
            if len(geom_pts) < 2:
                continue
            seen_ways.add(osm_id)
            hw = tags.get("highway", "service")
            is_foot = hw in {"footway", "pedestrian", "path", "steps"}
            ways.append({
                "type": "Feature",
                "id": osm_id,
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[round(pt["lon"], 6), round(pt["lat"], 6)] for pt in geom_pts],
                },
                "properties": {
                    "osm_id": osm_id,
                    "highway": hw,
                    "category": "footway" if is_foot else "driveway",
                    "service": tags.get("service", ""),
                    "access": tags.get("access", ""),
                    "oneway": tags.get("oneway", ""),
                    "tunnel": tags.get("tunnel", ""),
                    "name": tags.get("name", ""),
                },
            })
            continue

        if "building" not in tags:
            continue

        osm_id = f"{etype}/{eid}"
        if osm_id in seen_buildings:
            continue

        geometry: dict[str, Any] | None = None
        centroid_ring: list[list[float]] = []

        if etype == "way":
            geom_pts = el.get("geometry") or []
            if len(geom_pts) < 3:
                continue
            ring = [[round(pt["lon"], 6), round(pt["lat"], 6)] for pt in geom_pts]
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            geometry = {"type": "Polygon", "coordinates": [ring]}
            centroid_ring = ring
        elif etype == "relation":
            rings = stitch_way_rings(el.get("members") or [])
            if not rings:
                continue
            if len(rings) == 1:
                geometry = {"type": "Polygon", "coordinates": [rings[0]]}
            else:
                geometry = {"type": "MultiPolygon", "coordinates": [[r] for r in rings]}
            centroid_ring = rings[0]

        if not geometry:
            continue

        seen_buildings.add(osm_id)
        height_m, levels, has_explicit_height = parse_height(tags)
        lon, lat = polygon_centroid(centroid_ring)
        has_facade = bool(tags.get("building:colour") or tags.get("building:material"))
        name = tags.get("name") or tags.get("name:ru") or tags.get("name:kk") or ""
        address = build_address(tags)

        buildings.append({
            "type": "Feature",
            "id": osm_id,
            "geometry": geometry,
            "properties": {
                "osm_id": osm_id,
                "name": name,
                "address": address,
                "housenumber": tags.get("addr:housenumber", ""),
                "street": tags.get("addr:street", ""),
                "building_type": tags.get("building", "yes"),
                "osm_height": height_m,
                "osm_levels": levels,
                "has_osm_height": has_explicit_height,
                "has_osm_facade": has_facade,
                "osm_colour": tags.get("building:colour", ""),
                "osm_material": tags.get("building:material", ""),
                "centroid": [lon, lat],
            },
        })

    def write_fc(filename: str, features: list[dict[str, Any]]) -> None:
        out = {
            "type": "FeatureCollection",
            "metadata": {
                "city": "Astana",
                "area": "Left Bank Showcase 2x2 km",
                "bbox": list(BBOX),
                "source": "OpenStreetMap via Overpass API",
                "count": len(features),
            },
            "features": features,
        }
        path = DATA_DIR / filename
        path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {len(features):4d} features -> {path}")

    write_fc("astana_left_bank_buildings.geojson", buildings)
    write_fc("astana_left_bank_entrances.geojson", entrances)
    write_fc("astana_left_bank_barriers.geojson", barriers)
    write_fc("astana_left_bank_pois.geojson", pois)
    write_fc("astana_left_bank_ways.geojson", ways)

    with_height = sum(1 for b in buildings if b["properties"]["has_osm_height"])
    with_facade = sum(1 for b in buildings if b["properties"]["has_osm_facade"])
    with_addr = sum(1 for b in buildings if b["properties"]["housenumber"])
    print(
        f"\nSummary: {len(buildings)} buildings | "
        f"height/levels: {with_height} ({round(100 * with_height / max(1, len(buildings)))}%) | "
        f"facade: {with_facade} ({round(100 * with_facade / max(1, len(buildings)))}%) | "
        f"address: {with_addr} ({round(100 * with_addr / max(1, len(buildings)))}%)"
    )


if __name__ == "__main__":
    main()
