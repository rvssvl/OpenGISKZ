export interface FacadeSpec {
  material:
    | "glass_curtain"
    | "ventilated_panel"
    | "brick"
    | "stucco"
    | "concrete"
    | "stone"
    | "mixed";
  primary_color: string;
  accent_color: string;
  roof_color: string;
  roof_type: "flat" | "pitched" | "dome" | "stepped";
  window_style: "grid" | "ribbon" | "panoramic" | "arched" | "loggia";
  balconies: boolean;
  window_ratio: number;
}

export interface SignageItem {
  name: string;
  category: string;
  floor: number;
  side?: string | null;
}

export interface GroundFloorSpec {
  has_commercial: boolean;
  color: string;
  height_m: number;
  signage: SignageItem[];
}

export interface EntranceSpec {
  number: string;
  side: string;
  lat?: number | null;
  lon?: number | null;
  has_ramp?: boolean | null;
}

export interface BarrierSpec {
  kind: string;
  access: string;
  note?: string | null;
}

export interface LogisticsSpec {
  entrances: EntranceSpec[];
  barriers: BarrierSpec[];
  dropoff_note?: string | null;
}

export interface PassportMeta {
  source: string;
  vlm_provider: string;
  confidence: number;
  contributor: string;
  updated_at: string;
  preview_url?: string | null;
  card_url?: string | null;
  detected_address?: string | null;
  capture_lat?: number | null;
  capture_lon?: number | null;
  capture_heading?: number | null;
  frames_used: number;
  privacy_blurred_regions: number;
  summary_ru?: string | null;
}

export interface BuildingPassport {
  osm_id: string;
  name?: string | null;
  levels: number;
  height_m: number;
  sections: number;
  facade: FacadeSpec;
  ground_floor: GroundFloorSpec;
  logistics: LogisticsSpec;
  meta: PassportMeta;
}

export interface BuildingProps {
  osm_id: string;
  name: string;
  address: string;
  display_name: string;
  building_type: string;
  osm_height: number;
  osm_levels: number | null;
  has_osm_height: boolean;
  has_osm_facade: boolean;
  centroid: [number, number];
  is_digitized: boolean;
  render_height: number;
  render_levels: number;
  ground_height: number;
  ground_color: string;
  has_commercial: boolean;
  facade_color: string;
  facade_accent: string;
  facade_material: FacadeSpec["material"];
  window_style: FacadeSpec["window_style"];
  roof_color: string;
  balconies: boolean;
  entrances_count: number;
  signage_count: number;
  contributor: string;
  updated_at: string;
  preview_url: string | null;
  card_url: string | null;
  facade_pattern?: string;
  passport: BuildingPassport | null;
  last_mile_points?: LastMilePoint[];
}

export type LastMileKind =
  | "entrance"
  | "barrier"
  | "dropoff"
  | "passage"
  | "business_entry"
  | "driveway_note";

export interface LastMilePoint {
  id: string;
  kind: LastMileKind;
  lat: number;
  lon: number;
  osm_id?: string | null;
  ref: string;
  flats?: string | null;
  access: "yes" | "delivery_ok" | "customers" | "private" | "no_cars" | "blocked";
  side: "courtyard" | "street" | "stylobate" | "unknown";
  has_ramp?: boolean | null;
  note?: string | null;
  contributor: string;
  preview_url?: string | null;
  source?: string;
  created_at: string;
}

export interface SearchResultItem {
  type: "building" | "poi";
  osm_id?: string | null;
  title: string;
  subtitle: string;
  coordinates: [number, number];
  dropoff_coordinates?: [number, number] | null;
  dropoff_note?: string | null;
  barrier_warning: boolean;
  is_digitized: boolean;
  matched_entrance?: {
    ref: string;
    flats?: string | null;
    side: string;
    exact: boolean;
  } | null;
}

export interface ChangelogEntry {
  id: number;
  action: string;
  osm_id?: string | null;
  summary: string;
  contributor: string;
  source: string;
  created_at: string;
}

export interface RouteResponse {
  mode: "car_to_door" | "foot";
  engine: string;
  target: {
    osm_id?: string | null;
    title: string;
    address: string;
    entrance_ref?: string | null;
    flats?: string | null;
    door_coord: [number, number];
    dropoff_coord?: [number, number] | null;
  };
  summary: {
    total_distance_m: number;
    total_duration_s: number;
    drive_distance_m: number;
    drive_duration_s: number;
    walk_distance_m: number;
    walk_duration_s: number;
  };
  drive_geojson: GeoJSON.LineString | null;
  walk_geojson: GeoJSON.LineString;
  warnings: string[];
  tips: string[];
}

export interface BuildingFeature {
  type: "Feature";
  id: string;
  geometry: GeoJSON.Polygon | GeoJSON.MultiPolygon;
  properties: BuildingProps;
}

export interface BuildingsGeoJSON {
  type: "FeatureCollection";
  metadata: {
    city?: string;
    area?: string;
    bbox?: number[];
    count?: number;
    digitized_count?: number;
  };
  features: BuildingFeature[];
}

export interface NearestCandidate {
  osm_id: string;
  name: string;
  address: string;
  label: string;
  distance_m: number;
  bearing_deg: number;
  centroid: [number, number];
  is_digitized: boolean;
  levels: number | null;
}

export interface StatsResponse {
  area: string;
  total_buildings: number;
  digitized_buildings: number;
  coverage_pct: number;
  osm_baseline: {
    with_height: number;
    with_facade: number;
    entrances: number;
    barriers: number;
    pois: number;
  };
  community_added: {
    entrances: number;
    exact_entrances?: number;
    dropoffs?: number;
    passages?: number;
    signage: number;
    barriers: number;
    total_last_mile_points?: number;
  };
  recent_captures: Array<{
    osm_id: string;
    name: string;
    address: string;
    levels: number;
    facade_color: string;
    contributor: string;
    source: string;
    updated_at: string;
    card_url?: string | null;
    centroid?: [number, number];
  }>;
}

export interface ValidationReport {
  validator_version: string;
  status: "verified" | "pending_review" | "rejected";
  is_real_street_scene: boolean;
  has_third_party_watermark: boolean;
  matches_osm_context: boolean;
  suspicious_prompt_injection: boolean;
  geo_distance_m?: number | null;
  frame_phash?: string | null;
  duplicate_of_hash?: string | null;
  reasons: string[];
}

export interface CaptureJobStatus {
  job_id: string;
  status:
    | "queued"
    | "extracting_frames"
    | "blurring_privacy"
    | "analyzing_vlm"
    | "generating_card"
    | "pending_review"
    | "rejected"
    | "done"
    | "failed";
  progress: number;
  stage_label: string;
  osm_id?: string | null;
  building_label?: string | null;
  passport?: BuildingPassport | null;
  validation?: ValidationReport | null;
  submission_id?: string | null;
  card_url?: string | null;
  preview_url?: string | null;
  error?: string | null;
  created_at: string;
  updated_at: string;
}
