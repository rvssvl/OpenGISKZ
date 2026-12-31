import type {
  BuildingsGeoJSON,
  CaptureJobStatus,
  ChangelogEntry,
  LastMileKind,
  LastMilePoint,
  NearestCandidate,
  RouteResponse,
  SearchResultItem,
  StatsResponse,
} from "./types";

const API_BASE = "/api";

async function jsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      if (err?.detail) msg = String(err.detail);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export async function fetchHealth(): Promise<{
  status: string;
  vlm_mode: string;
  buildings_total: number;
  buildings_digitized: number;
}> {
  return jsonOrThrow(await fetch(`${API_BASE}/health`));
}

export async function fetchStats(): Promise<StatsResponse> {
  return jsonOrThrow(await fetch(`${API_BASE}/stats`));
}

export async function fetchBuildings(): Promise<BuildingsGeoJSON> {
  return jsonOrThrow(await fetch(`${API_BASE}/buildings`));
}

export async function fetchLayer(
  layer: "entrances" | "barriers" | "pois" | "ways" | "last_mile"
): Promise<GeoJSON.FeatureCollection> {
  return jsonOrThrow(await fetch(`${API_BASE}/layers/${layer}`));
}

export async function searchPlaces(query: string): Promise<SearchResultItem[]> {
  const params = new URLSearchParams({ q: query, limit: "8" });
  const data = await jsonOrThrow<{ results: SearchResultItem[] }>(
    await fetch(`${API_BASE}/search?${params.toString()}`)
  );
  return data.results;
}

export async function createLastMilePoint(payload: {
  kind: LastMileKind;
  lat: number;
  lon: number;
  osm_id?: string | null;
  ref: string;
  flats?: string;
  access: LastMilePoint["access"];
  side: LastMilePoint["side"];
  note?: string;
  contributor: string;
}): Promise<LastMilePoint> {
  return jsonOrThrow(
    await fetch(`${API_BASE}/last-mile`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  );
}

export async function fetchChangelog(): Promise<ChangelogEntry[]> {
  return jsonOrThrow(await fetch(`${API_BASE}/changelog?limit=30`));
}

export async function fetchLastMileRoute(params: {
  start_lat: number;
  start_lon: number;
  target_osm_id?: string | null;
  entrance_ref?: string | null;
  end_lat?: number | null;
  end_lon?: number | null;
  mode?: "car_to_door" | "foot";
}): Promise<RouteResponse> {
  const qs = new URLSearchParams({
    start_lat: String(params.start_lat),
    start_lon: String(params.start_lon),
    mode: params.mode || "car_to_door",
  });
  if (params.target_osm_id) qs.set("target_osm_id", params.target_osm_id);
  if (params.entrance_ref) qs.set("entrance_ref", params.entrance_ref);
  if (params.end_lat !== undefined && params.end_lat !== null) qs.set("end_lat", String(params.end_lat));
  if (params.end_lon !== undefined && params.end_lon !== null) qs.set("end_lon", String(params.end_lon));
  return jsonOrThrow(await fetch(`${API_BASE}/route?${qs.toString()}`));
}

export async function fetchNearestBuildings(
  lat: number,
  lon: number,
  heading?: number | null
): Promise<NearestCandidate[]> {
  const params = new URLSearchParams({
    lat: String(lat),
    lon: String(lon),
    limit: "5",
  });
  if (heading !== undefined && heading !== null && !Number.isNaN(heading)) {
    params.set("heading", String(heading));
  }
  const data = await jsonOrThrow<{ candidates: NearestCandidate[] }>(
    await fetch(`${API_BASE}/buildings/nearest?${params.toString()}`)
  );
  return data.candidates;
}

export async function submitCapture(payload: {
  file: File;
  osm_id?: string | null;
  lat?: number | null;
  lon?: number | null;
  heading?: number | null;
  contributor: string;
  note?: string;
}): Promise<CaptureJobStatus> {
  const fd = new FormData();
  fd.append("file", payload.file);
  if (payload.osm_id) fd.append("osm_id", payload.osm_id);
  if (payload.lat !== undefined && payload.lat !== null) fd.append("lat", String(payload.lat));
  if (payload.lon !== undefined && payload.lon !== null) fd.append("lon", String(payload.lon));
  if (payload.heading !== undefined && payload.heading !== null)
    fd.append("heading", String(payload.heading));
  fd.append("contributor", payload.contributor || "Житель Астаны");
  if (payload.note) fd.append("note", payload.note);

  return jsonOrThrow(
    await fetch(`${API_BASE}/capture`, {
      method: "POST",
      body: fd,
    })
  );
}

export async function fetchJob(jobId: string): Promise<CaptureJobStatus> {
  return jsonOrThrow(await fetch(`${API_BASE}/jobs/${encodeURIComponent(jobId)}`));
}
