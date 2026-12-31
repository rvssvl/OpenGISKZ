from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator
import re

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def normalize_hex(value: str, fallback: str) -> str:
    if not value:
        return fallback
    v = value.strip()
    if not v.startswith("#"):
        v = "#" + v
    if len(v) == 4 and all(c in "0123456789abcdefABCDEF" for c in v[1:]):
        v = "#" + "".join(ch * 2 for ch in v[1:])
    if HEX_RE.match(v):
        return v.upper()
    return fallback


class FacadeSpec(BaseModel):
    material: Literal[
        "glass_curtain",
        "ventilated_panel",
        "brick",
        "stucco",
        "concrete",
        "stone",
        "mixed",
    ] = "ventilated_panel"
    primary_color: str = Field(default="#D8CFC2", description="Main facade hex color")
    accent_color: str = Field(default="#5A6B7C", description="Trim/balcony/accent hex color")
    roof_color: str = Field(default="#475569", description="Roof slab hex color")
    roof_type: Literal["flat", "pitched", "dome", "stepped"] = "flat"
    window_style: Literal["grid", "ribbon", "panoramic", "arched", "loggia"] = "grid"
    balconies: bool = False
    window_ratio: float = Field(default=0.42, ge=0.1, le=0.9)

    @field_validator("primary_color", mode="before")
    @classmethod
    def _val_primary(cls, v: str) -> str:
        return normalize_hex(str(v), "#D8CFC2")

    @field_validator("accent_color", mode="before")
    @classmethod
    def _val_accent(cls, v: str) -> str:
        return normalize_hex(str(v), "#5A6B7C")

    @field_validator("roof_color", mode="before")
    @classmethod
    def _val_roof(cls, v: str) -> str:
        return normalize_hex(str(v), "#475569")


class SignageItem(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    category: Literal[
        "cafe",
        "shop",
        "pharmacy",
        "bank",
        "restaurant",
        "beauty",
        "office",
        "clinic",
        "other",
    ] = "other"
    floor: int = Field(default=1, ge=0, le=5)
    side: str | None = None


class GroundFloorSpec(BaseModel):
    has_commercial: bool = False
    color: str = Field(default="#334155")
    height_m: float = Field(default=4.2, ge=2.5, le=9.0)
    signage: list[SignageItem] = Field(default_factory=list)

    @field_validator("color", mode="before")
    @classmethod
    def _val_color(cls, v: str) -> str:
        return normalize_hex(str(v), "#334155")


class EntranceSpec(BaseModel):
    number: str = Field(default="1", max_length=32)
    side: Literal[
        "north", "south", "east", "west", "courtyard", "street", "unknown"
    ] = "street"
    lat: float | None = None
    lon: float | None = None
    has_ramp: bool | None = None


class BarrierSpec(BaseModel):
    kind: Literal["lift_gate", "gate", "bollard", "fence"] = "lift_gate"
    access: Literal["private", "customers", "yes", "unknown"] = "unknown"
    note: str | None = None


class LogisticsSpec(BaseModel):
    entrances: list[EntranceSpec] = Field(default_factory=list)
    barriers: list[BarrierSpec] = Field(default_factory=list)
    dropoff_note: str | None = None


class ValidationReport(BaseModel):
    validator_version: str = "opengiskz-validator/v1.1"
    status: Literal["verified", "pending_review", "rejected"] = "verified"
    is_real_street_scene: bool = True
    has_third_party_watermark: bool = False
    matches_osm_context: bool = True
    suspicious_prompt_injection: bool = False
    geo_distance_m: float | None = None
    exif_distance_m: float | None = None
    exif_captured_at: str | None = None
    contributor_trust_level: int = 0
    frame_phash: str | None = None
    duplicate_of_hash: str | None = None
    reasons: list[str] = Field(default_factory=list)


class PassportMeta(BaseModel):
    source: Literal["phone_video", "phone_photo", "dashcam", "kartaview", "seed"] = "phone_video"
    vlm_provider: str = "local_color_fallback"
    validator_version: str = "opengiskz-validator/v1.0"
    verification_status: Literal["verified", "pending_review"] = "verified"
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    contributor: str = "Анонимный житель"
    updated_at: str
    preview_url: str | None = None
    card_url: str | None = None
    detected_address: str | None = None
    capture_lat: float | None = None
    capture_lon: float | None = None
    capture_heading: float | None = None
    frames_used: int = 1
    privacy_blurred_regions: int = 0
    summary_ru: str | None = None
    validation: ValidationReport | None = None


class BuildingPassport(BaseModel):
    osm_id: str
    name: str | None = None
    levels: int = Field(default=5, ge=1, le=90)
    height_m: float = Field(default=17.0, ge=3.0, le=350.0)
    sections: int = Field(default=1, ge=1, le=20)
    facade: FacadeSpec = Field(default_factory=FacadeSpec)
    ground_floor: GroundFloorSpec = Field(default_factory=GroundFloorSpec)
    logistics: LogisticsSpec = Field(default_factory=LogisticsSpec)
    meta: PassportMeta


class VLMExtraction(BaseModel):
    """Structured response expected from any VLM backend."""

    name: str | None = None
    detected_address: str | None = None
    levels: int | None = Field(default=None, ge=1, le=90)
    sections: int = Field(default=1, ge=1, le=20)
    facade: FacadeSpec = Field(default_factory=FacadeSpec)
    ground_floor: GroundFloorSpec = Field(default_factory=GroundFloorSpec)
    logistics: LogisticsSpec = Field(default_factory=LogisticsSpec)
    confidence: float = Field(default=0.82, ge=0.0, le=1.0)
    summary_ru: str = ""
    # Open anti-fake signals returned by the VLM validator
    is_real_street_scene: bool = True
    has_third_party_watermark: bool = False
    matches_osm_context: bool = True
    suspicious_prompt_injection: bool = False
    anti_fake_note: str | None = None


class LastMileVLMExtraction(BaseModel):
    """Structured VLM extraction for street/courtyard/driveway/barrier/entrance media + note."""

    kind: Literal["entrance", "barrier", "dropoff", "passage", "business_entry", "driveway_note"] = "driveway_note"
    ref: str = Field(default="", max_length=64)
    flats: str | None = Field(default=None, max_length=48)
    access: Literal["yes", "delivery_ok", "customers", "private", "no_cars", "blocked"] = "yes"
    side: Literal["courtyard", "street", "stylobate", "unknown"] = "street"
    has_ramp: bool | None = None
    note: str = Field(default="", max_length=240)
    confidence: float = Field(default=0.80, ge=0.0, le=1.0)
    is_real_street_scene: bool = True
    has_third_party_watermark: bool = False
    suspicious_prompt_injection: bool = False
    anti_fake_note: str | None = None


class CaptureJobStatus(BaseModel):
    job_id: str
    capture_kind: Literal["building", "last_mile"] = "building"
    status: Literal[
        "queued",
        "extracting_frames",
        "blurring_privacy",
        "analyzing_vlm",
        "generating_card",
        "pending_review",
        "rejected",
        "done",
        "failed",
    ]
    progress: int = Field(ge=0, le=100)
    queue_position: int | None = None
    stage_label: str
    osm_id: str | None = None
    building_label: str | None = None
    passport: BuildingPassport | None = None
    last_mile_point: "LastMilePoint | None" = None
    validation: ValidationReport | None = None
    submission_id: str | None = None
    card_url: str | None = None
    preview_url: str | None = None
    error: str | None = None
    created_at: str
    updated_at: str


class PassportVersion(BaseModel):
    version_id: int
    osm_id: str
    contributor: str
    source: str
    saved_at: str
    passport: BuildingPassport


class LastMilePointCreate(BaseModel):
    kind: Literal["entrance", "barrier", "dropoff", "passage", "business_entry", "driveway_note"]
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    osm_id: str | None = None
    ref: str = Field(default="", max_length=64)
    flats: str | None = Field(default=None, max_length=48)
    access: Literal["yes", "delivery_ok", "customers", "private", "no_cars", "blocked"] = "yes"
    side: Literal["courtyard", "street", "stylobate", "unknown"] = "courtyard"
    has_ramp: bool | None = None
    note: str | None = Field(default=None, max_length=240)
    contributor: str = Field(default="Житель Астаны", max_length=64)
    preview_url: str | None = None
    source: str = Field(default="community_pin", max_length=32)


class LastMilePoint(LastMilePointCreate):
    id: str
    created_at: str


class PendingSubmission(BaseModel):
    submission_id: str
    submission_type: Literal["building", "last_mile"] = "building"
    osm_id: str | None = None
    status: Literal["pending_review", "approved", "rejected"]
    passport: BuildingPassport | None = None
    last_mile_point: LastMilePoint | None = None
    validation: ValidationReport
    contributor: str
    contributor_id: str | None = None
    created_at: str
    reviewed_at: str | None = None


class ContributorTrust(BaseModel):
    contributor_id: str
    display_name: str
    approved_count: int = 0
    rejected_count: int = 0
    trust_level: int = 0
    is_banned: bool = False
    updated_at: str


class ChangelogEntry(BaseModel):
    id: int
    action: str
    osm_id: str | None = None
    summary: str
    contributor: str
    source: str
    created_at: str

