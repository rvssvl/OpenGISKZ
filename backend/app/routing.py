"""Last-mile door-to-door routing for OpenGISKZ.

Combines:
1. Open OSRM road routing (car leg: origin -> exact building drop-off point)
   with automatic fallback to a local Dijkstra graph over Astana OSM ways.
2. Local OSM courtyard walkway Dijkstra graph (pedestrian tail: drop-off -> exact entrance door)
   respecting footways, arches, and private barriers.
"""

from __future__ import annotations

import heapq
import math
from typing import Any

import httpx

from .config import settings
from .storage import Store, haversine_m


class LocalOSMGraph:
    """Lightweight in-memory Dijkstra router over cached OSM driveways & footways."""

    def __init__(self, ways_fc: dict[str, Any]) -> None:
        self.nodes: list[tuple[float, float]] = []  # (lon, lat)
        self._node_idx: dict[tuple[float, float], int] = {}
        # adj[u] = list of (v, dist_m, category)
        self.adj: list[list[tuple[int, float, str]]] = []
        self._build(ways_fc)

    def _get_or_add(self, lon: float, lat: float) -> int:
        key = (round(lon, 6), round(lat, 6))
        idx = self._node_idx.get(key)
        if idx is None:
            idx = len(self.nodes)
            self.nodes.append(key)
            self._node_idx[key] = idx
            self.adj.append([])
        return idx

    def _build(self, ways_fc: dict[str, Any]) -> None:
        for feat in ways_fc.get("features", []):
            geom = feat.get("geometry") or {}
            if geom.get("type") != "LineString":
                continue
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                continue
            props = feat.get("properties") or {}
            category = str(props.get("category") or "driveway")
            oneway = str(props.get("oneway") or "").lower() in {"yes", "1", "true"}

            prev_idx = self._get_or_add(float(coords[0][0]), float(coords[0][1]))
            for pt in coords[1:]:
                cur_idx = self._get_or_add(float(pt[0]), float(pt[1]))
                if cur_idx == prev_idx:
                    continue
                lon1, lat1 = self.nodes[prev_idx]
                lon2, lat2 = self.nodes[cur_idx]
                dist = haversine_m(lat1, lon1, lat2, lon2)
                self.adj[prev_idx].append((cur_idx, dist, category))
                # Pedestrians can always walk both ways; cars respect oneway on driveways
                if not oneway or category == "footway":
                    self.adj[cur_idx].append((prev_idx, dist, category))
                else:
                    self.adj[cur_idx].append((prev_idx, dist, "footway"))
                prev_idx = cur_idx

    def nearest_node(
        self, lat: float, lon: float, allowed_categories: set[str] | None = None
    ) -> tuple[int | None, float]:
        best_idx: int | None = None
        best_dist = math.inf
        for idx, (nlon, nlat) in enumerate(self.nodes):
            if allowed_categories is not None:
                if not any(cat in allowed_categories for _, _, cat in self.adj[idx]):
                    continue
            d = haversine_m(lat, lon, nlat, nlon)
            if d < best_dist:
                best_dist = d
                best_idx = idx
        return best_idx, best_dist

    def shortest_path(
        self,
        start_lat: float,
        start_lon: float,
        end_lat: float,
        end_lon: float,
        *,
        mode: str = "foot",
        max_snap_m: float = 160.0,
    ) -> tuple[list[list[float]], float]:
        allowed = {"footway", "driveway"} if mode == "foot" else {"driveway"}
        s_idx, s_dist = self.nearest_node(start_lat, start_lon, allowed)
        e_idx, e_dist = self.nearest_node(end_lat, end_lon, allowed)

        direct_dist = haversine_m(start_lat, start_lon, end_lat, end_lon)
        if (
            s_idx is None
            or e_idx is None
            or s_dist > max_snap_m
            or e_dist > max_snap_m
            or direct_dist < 22.0
        ):
            return [[round(start_lon, 6), round(start_lat, 6)], [round(end_lon, 6), round(end_lat, 6)]], direct_dist

        # Dijkstra
        dist_map: dict[int, float] = {s_idx: 0.0}
        prev_map: dict[int, int] = {}
        pq: list[tuple[float, int]] = [(0.0, s_idx)]

        while pq:
            cur_d, u = heapq.heappop(pq)
            if cur_d > dist_map.get(u, math.inf):
                continue
            if u == e_idx:
                break
            for v, w, cat in self.adj[u]:
                if cat not in allowed:
                    continue
                # Slight preference for real footways over driveways when walking
                cost = w * (0.95 if (mode == "foot" and cat == "footway") else 1.0)
                nd = cur_d + cost
                if nd < dist_map.get(v, math.inf):
                    dist_map[v] = nd
                    prev_map[v] = u
                    heapq.heappush(pq, (nd, v))

        if e_idx not in dist_map:
            return [[round(start_lon, 6), round(start_lat, 6)], [round(end_lon, 6), round(end_lat, 6)]], direct_dist

        # Reconstruct path
        chain: list[int] = []
        cur: int | None = e_idx
        while cur is not None:
            chain.append(cur)
            cur = prev_map.get(cur)
        chain.reverse()

        coords: list[list[float]] = [[round(start_lon, 6), round(start_lat, 6)]]
        for nid in chain:
            nlon, nlat = self.nodes[nid]
            coords.append([nlon, nlat])
        coords.append([round(end_lon, 6), round(end_lat, 6)])

        # Calculate exact real polyline distance
        total_m = 0.0
        for a, b in zip(coords, coords[1:]):
            total_m += haversine_m(a[1], a[0], b[1], b[0])

        # If graph path is absurdly circuitous for a tiny courtyard hop, keep direct foot hop
        if mode == "foot" and direct_dist < 80.0 and total_m > direct_dist * 3.5:
            return [[round(start_lon, 6), round(start_lat, 6)], [round(end_lon, 6), round(end_lat, 6)]], direct_dist

        return coords, total_m


_cached_graph: LocalOSMGraph | None = None


def get_local_graph(store: Store) -> LocalOSMGraph:
    global _cached_graph
    if _cached_graph is None:
        _cached_graph = LocalOSMGraph(store.get_merged_layer_geojson("ways"))
    return _cached_graph


async def _fetch_osrm_car_route(
    start_lon: float,
    start_lat: float,
    end_lon: float,
    end_lat: float,
) -> tuple[list[list[float]], float, float] | None:
    url = (
        f"{settings.osrm_base_url.rstrip('/')}/route/v1/driving/"
        f"{start_lon:.6f},{start_lat:.6f};{end_lon:.6f},{end_lat:.6f}"
    )
    params = {"overview": "full", "geometries": "geojson"}
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        routes = data.get("routes") or []
        if not routes:
            return None
        r = routes[0]
        coords = r["geometry"]["coordinates"]
        return coords, float(r["distance"]), float(r["duration"])
    except Exception:
        return None


async def compute_last_mile_route(
    store: Store,
    *,
    start_lat: float,
    start_lon: float,
    target_osm_id: str | None = None,
    entrance_ref: str | None = None,
    end_lat: float | None = None,
    end_lon: float | None = None,
    mode: str = "car_to_door",
) -> dict[str, Any]:
    """Compute a complete open last-mile route: Car leg -> Drop-off + Walking tail -> Entrance door."""
    graph = get_local_graph(store)

    target_title = "Точка назначения"
    target_address = ""
    matched_ref: str | None = None
    matched_flats: str | None = None
    door_coord: list[float] | None = None
    dropoff_coord: list[float] | None = None
    warnings: list[str] = []
    tips: list[str] = []

    if target_osm_id:
        bldg = store.get_osm_building(target_osm_id)
        if bldg:
            props = bldg["properties"]
            passport = store.get_passport(target_osm_id)
            lm_pts = store.list_last_mile_points(osm_id=target_osm_id)

            target_title = (passport.name if passport and passport.name else None) or props.get("name") or props.get("address") or target_osm_id
            target_address = props.get("address") or ""

            # 1. Pick exact entrance door if mapped
            entrances = [pt for pt in lm_pts if pt.kind == "entrance"]
            chosen_ent = None
            if entrance_ref:
                chosen_ent = next(
                    (e for e in entrances if e.ref.lower() == entrance_ref.strip().lower()),
                    None,
                )
            if chosen_ent is None and entrances:
                chosen_ent = entrances[0]

            if chosen_ent:
                door_coord = [chosen_ent.lon, chosen_ent.lat]
                matched_ref = chosen_ent.ref
                matched_flats = chosen_ent.flats
                if chosen_ent.note:
                    tips.append(f"🚪 Подъезд {chosen_ent.ref}: {chosen_ent.note}")
            else:
                door_coord = list(props["centroid"])

            # 2. Pick mapped drop-off point for car leg
            dropoff_pt = next((pt for pt in lm_pts if pt.kind == "dropoff"), None)
            if dropoff_pt:
                dropoff_coord = [dropoff_pt.lon, dropoff_pt.lat]
                tips.append(f"🚕 Высадка авто ({dropoff_pt.ref}): {dropoff_pt.note or 'удобный подъезд без заезда во двор'}")
            elif passport and passport.logistics.dropoff_note:
                tips.append(f"🚕 {passport.logistics.dropoff_note}")

            # 3. Collect barriers & pedestrian passage hints
            barriers = [pt for pt in lm_pts if pt.kind == "barrier"]
            for b in barriers:
                if b.access in {"private", "no_cars"}:
                    warnings.append(
                        f"🚧 {b.ref or 'Шлагбаум'} (закрыт для авто): {b.note or 'остановитесь у точки высадки и пройдите пешком'}"
                    )
                else:
                    tips.append(f"🚧 {b.ref or 'Шлагбаум'} ({b.access}): {b.note or ''}".strip())
            if not barriers and passport and passport.logistics.barriers:
                for b in passport.logistics.barriers:
                    warnings.append(f"🚧 {b.kind}: {b.note or b.access}")

            passages = [pt for pt in lm_pts if pt.kind == "passage"]
            for ps in passages:
                tips.append(f"🚶 Пеший проход ({ps.ref}): {ps.note or 'свободный вход для курьеров'}")

            driveway_notes = [pt for pt in lm_pts if pt.kind == "driveway_note"]
            for dn in driveway_notes:
                if dn.access in {"blocked", "no_cars", "private"}:
                    warnings.append(f"🚧 {dn.ref or 'Проезд'}: {dn.note or dn.access}")
                else:
                    tips.append(f"🛣️ {dn.ref or 'Заезд'}: {dn.note or ''}".strip())

    if door_coord is None:
        if end_lat is None or end_lon is None:
            raise ValueError("Укажите target_osm_id или координаты назначения (end_lat, end_lon)")
        door_coord = [round(end_lon, 6), round(end_lat, 6)]

    # Pure pedestrian mode
    if mode == "foot":
        walk_coords, walk_dist = graph.shortest_path(
            start_lat, start_lon, door_coord[1], door_coord[0], mode="foot", max_snap_m=400.0
        )
        walk_dur = round(walk_dist / 1.33, 1)  # ~4.8 km/h
        return {
            "mode": "foot",
            "engine": "local_osm_walkway_graph",
            "target": {
                "osm_id": target_osm_id,
                "title": target_title,
                "address": target_address,
                "entrance_ref": matched_ref,
                "flats": matched_flats,
                "door_coord": door_coord,
                "dropoff_coord": None,
            },
            "summary": {
                "total_distance_m": round(walk_dist, 1),
                "total_duration_s": walk_dur,
                "drive_distance_m": 0.0,
                "drive_duration_s": 0.0,
                "walk_distance_m": round(walk_dist, 1),
                "walk_duration_s": walk_dur,
            },
            "drive_geojson": None,
            "walk_geojson": {"type": "LineString", "coordinates": walk_coords},
            "warnings": warnings,
            "tips": tips,
        }

    # Car-to-door mode: Leg 1 (Car to drop-off) + Leg 2 (Walk from drop-off to entrance door)
    car_target = dropoff_coord or door_coord
    osrm_res = await _fetch_osrm_car_route(start_lon, start_lat, car_target[0], car_target[1])

    if osrm_res is not None:
        drive_coords, drive_dist, drive_dur = osrm_res
        engine = "osrm+local_osm_walkway"
    else:
        drive_coords, drive_dist = graph.shortest_path(
            start_lat, start_lon, car_target[1], car_target[0], mode="car", max_snap_m=300.0
        )
        drive_dur = round(drive_dist / 6.94, 1)  # ~25 km/h urban avg
        engine = "local_osm_graph_fallback"

    # Actual car endpoint (last point of road polyline) -> walk to exact door
    car_end = drive_coords[-1] if drive_coords else car_target
    actual_dropoff = dropoff_coord or [round(car_end[0], 6), round(car_end[1], 6)]

    walk_coords, walk_dist = graph.shortest_path(
        actual_dropoff[1], actual_dropoff[0], door_coord[1], door_coord[0], mode="foot", max_snap_m=180.0
    )
    walk_dur = round(walk_dist / 1.33, 1)

    return {
        "mode": "car_to_door",
        "engine": engine,
        "target": {
            "osm_id": target_osm_id,
            "title": target_title,
            "address": target_address,
            "entrance_ref": matched_ref,
            "flats": matched_flats,
            "door_coord": door_coord,
            "dropoff_coord": actual_dropoff,
        },
        "summary": {
            "total_distance_m": round(drive_dist + walk_dist, 1),
            "total_duration_s": round(drive_dur + walk_dur, 1),
            "drive_distance_m": round(drive_dist, 1),
            "drive_duration_s": round(drive_dur, 1),
            "walk_distance_m": round(walk_dist, 1),
            "walk_duration_s": walk_dur,
        },
        "drive_geojson": {"type": "LineString", "coordinates": drive_coords},
        "walk_geojson": {"type": "LineString", "coordinates": walk_coords},
        "warnings": warnings,
        "tips": tips,
    }
