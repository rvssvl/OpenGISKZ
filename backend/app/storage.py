from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from .config import settings
from .schemas import (
    BuildingPassport,
    CaptureJobStatus,
    ChangelogEntry,
    ContributorTrust,
    LastMilePoint,
    LastMilePointCreate,
    PassportVersion,
    PendingSubmission,
    ValidationReport,
)

KZ_NORMALIZE = str.maketrans(
    {
        "қ": "к",
        "ұ": "у",
        "ү": "у",
        "ң": "н",
        "ә": "а",
        "ғ": "г",
        "ө": "о",
        "һ": "х",
        "і": "и",
        "ё": "е",
        "«": " ",
        "»": " ",
        "“": " ",
        "”": " ",
        '"': " ",
        ",": " ",
        ".": " ",
    }
)


def normalize_search_text(text: str) -> str:
    return " ".join(text.lower().translate(KZ_NORMALIZE).split())


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)
    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def angle_diff_deg(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return 360.0 - d if d > 180.0 else d


def _iter_outer_vertices(geometry: dict[str, Any]) -> list[tuple[float, float]]:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates") or []
    pts: list[tuple[float, float]] = []
    if gtype == "Polygon" and coords:
        for p in coords[0]:
            pts.append((float(p[0]), float(p[1])))
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly and poly[0]:
                for p in poly[0]:
                    pts.append((float(p[0]), float(p[1])))
    return pts


class Store:
    def __init__(self, data_dir: Path | None = None, db_path: Path | None = None) -> None:
        self.data_dir = data_dir or settings.data_dir
        self.db_path = db_path or settings.db_path
        self.data_dir.mkdir(parents=True, exist_ok=True)
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)
        settings.cards_dir.mkdir(parents=True, exist_ok=True)

        self._buildings_fc: dict[str, Any] = self._load_geojson("astana_left_bank_buildings.geojson")
        self._entrances_fc: dict[str, Any] = self._load_geojson("astana_left_bank_entrances.geojson")
        self._barriers_fc: dict[str, Any] = self._load_geojson("astana_left_bank_barriers.geojson")
        self._pois_fc: dict[str, Any] = self._load_geojson("astana_left_bank_pois.geojson")
        self._ways_fc: dict[str, Any] = self._load_geojson("astana_left_bank_ways.geojson")

        self._buildings_by_id: dict[str, dict[str, Any]] = {
            f["properties"]["osm_id"]: f for f in self._buildings_fc.get("features", [])
        }
        self._init_db()

    def _load_geojson(self, filename: str) -> dict[str, Any]:
        path = self.data_dir / filename
        if not path.exists():
            return {"type": "FeatureCollection", "metadata": {}, "features": []}
        return json.loads(path.read_text(encoding="utf-8"))

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS passports (
                    osm_id TEXT PRIMARY KEY,
                    passport_json TEXT NOT NULL,
                    contributor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    status_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS last_mile_points (
                    id TEXT PRIMARY KEY,
                    point_json TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    osm_id TEXT,
                    contributor TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS changelog (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    osm_id TEXT,
                    summary TEXT NOT NULL,
                    contributor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS passport_history (
                    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    osm_id TEXT NOT NULL,
                    passport_json TEXT NOT NULL,
                    contributor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    saved_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pending_submissions (
                    submission_id TEXT PRIMARY KEY,
                    submission_type TEXT NOT NULL DEFAULT 'building',
                    osm_id TEXT,
                    status TEXT NOT NULL,
                    passport_json TEXT,
                    last_mile_json TEXT,
                    validation_json TEXT NOT NULL,
                    contributor TEXT NOT NULL,
                    contributor_id TEXT,
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS contributor_trust (
                    contributor_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    approved_count INTEGER NOT NULL DEFAULT 0,
                    rejected_count INTEGER NOT NULL DEFAULT 0,
                    trust_level INTEGER NOT NULL DEFAULT 0,
                    is_banned INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS capture_queue (
                    job_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    contributor_id TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'queued',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frame_hashes (
                    phash TEXT NOT NULL,
                    osm_id TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Lightweight migrations for existing local SQLite DBs
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(pending_submissions)").fetchall()}
            if "submission_type" not in cols:
                conn.execute("ALTER TABLE pending_submissions ADD COLUMN submission_type TEXT NOT NULL DEFAULT 'building'")
            if "last_mile_json" not in cols:
                conn.execute("ALTER TABLE pending_submissions ADD COLUMN last_mile_json TEXT")
            if "contributor_id" not in cols:
                conn.execute("ALTER TABLE pending_submissions ADD COLUMN contributor_id TEXT")

    def _log_change(
        self,
        conn: sqlite3.Connection,
        *,
        action: str,
        osm_id: str | None,
        summary: str,
        contributor: str,
        source: str,
        created_at: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO changelog (action, osm_id, summary, contributor, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (action, osm_id, summary, contributor, source, created_at),
        )

    def building_count(self) -> int:
        return len(self._buildings_by_id)

    def get_osm_building(self, osm_id: str) -> dict[str, Any] | None:
        return self._buildings_by_id.get(osm_id)

    def get_passport(self, osm_id: str) -> BuildingPassport | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT passport_json FROM passports WHERE osm_id = ?", (osm_id,)
            ).fetchone()
        if not row:
            return None
        return BuildingPassport.model_validate_json(row["passport_json"])

    def list_passports(self) -> dict[str, BuildingPassport]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT osm_id, passport_json FROM passports ORDER BY updated_at DESC"
            ).fetchall()
        return {
            r["osm_id"]: BuildingPassport.model_validate_json(r["passport_json"])
            for r in rows
        }

    def save_passport(self, passport: BuildingPassport) -> None:
        label = passport.name or passport.meta.detected_address or passport.osm_id
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO passports (osm_id, passport_json, contributor, source, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(osm_id) DO UPDATE SET
                    passport_json = excluded.passport_json,
                    contributor = excluded.contributor,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (
                    passport.osm_id,
                    passport.model_dump_json(),
                    passport.meta.contributor,
                    passport.meta.source,
                    passport.meta.updated_at,
                ),
            )
            self._log_change(
                conn,
                action="passport_updated",
                osm_id=passport.osm_id,
                summary=f"Обновлён 3D-паспорт «{label}» ({passport.levels} эт., {passport.facade.material})",
                contributor=passport.meta.contributor,
                source=passport.meta.source,
                created_at=passport.meta.updated_at,
            )
            conn.execute(
                """
                INSERT INTO passport_history (osm_id, passport_json, contributor, source, saved_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    passport.osm_id,
                    passport.model_dump_json(),
                    passport.meta.contributor,
                    passport.meta.source,
                    passport.meta.updated_at,
                ),
            )
            if passport.meta.validation and passport.meta.validation.frame_phash:
                conn.execute(
                    "INSERT INTO frame_hashes (phash, osm_id, created_at) VALUES (?, ?, ?)",
                    (passport.meta.validation.frame_phash, passport.osm_id, passport.meta.updated_at),
                )

    def list_seen_hashes(self, limit: int = 500) -> list[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT phash FROM frame_hashes ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [str(r["phash"]) for r in rows]

    def list_passport_history(self, osm_id: str, limit: int = 20) -> list[PassportVersion]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT version_id, osm_id, passport_json, contributor, source, saved_at
                FROM passport_history
                WHERE osm_id = ?
                ORDER BY version_id DESC
                LIMIT ?
                """,
                (osm_id, limit),
            ).fetchall()
        return [
            PassportVersion(
                version_id=int(r["version_id"]),
                osm_id=r["osm_id"],
                contributor=r["contributor"],
                source=r["source"],
                saved_at=r["saved_at"],
                passport=BuildingPassport.model_validate_json(r["passport_json"]),
            )
            for r in rows
        ]

    def rollback_passport(self, osm_id: str, version_id: int, actor: str = "Модератор") -> BuildingPassport | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT passport_json FROM passport_history WHERE osm_id = ? AND version_id = ?",
                (osm_id, version_id),
            ).fetchone()
        if not row:
            return None
        restored = BuildingPassport.model_validate_json(row["passport_json"])
        restored.meta.updated_at = utc_now_iso()
        restored.meta.contributor = f"{restored.meta.contributor} (откат #{version_id})"
        self.save_passport(restored)
        with self._conn() as conn:
            self._log_change(
                conn,
                action="passport_rollback",
                osm_id=osm_id,
                summary=f"Откат паспорта {osm_id} к версии #{version_id}",
                contributor=actor,
                source="moderation",
                created_at=utc_now_iso(),
            )
        return restored

    def save_pending_submission(
        self,
        passport: BuildingPassport | None = None,
        validation: ValidationReport | None = None,
        *,
        last_mile_point: LastMilePoint | None = None,
        contributor_id: str | None = None,
    ) -> PendingSubmission:
        assert validation is not None
        sub_type = "last_mile" if last_mile_point is not None else "building"
        osm_id = (
            last_mile_point.osm_id
            if last_mile_point is not None
            else (passport.osm_id if passport else None)
        )
        contributor = (
            last_mile_point.contributor
            if last_mile_point is not None
            else (passport.meta.contributor if passport else "Участник")
        )
        sub_id = f"sub_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        sub = PendingSubmission(
            submission_id=sub_id,
            submission_type=sub_type,  # type: ignore[arg-type]
            osm_id=osm_id,
            status="pending_review",
            passport=passport,
            last_mile_point=last_mile_point,
            validation=validation,
            contributor=contributor,
            contributor_id=contributor_id,
            created_at=now,
            reviewed_at=None,
        )
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO pending_submissions
                    (submission_id, submission_type, osm_id, status, passport_json, last_mile_json,
                     validation_json, contributor, contributor_id, created_at, reviewed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sub.submission_id,
                    sub.submission_type,
                    sub.osm_id,
                    sub.status,
                    passport.model_dump_json() if passport else None,
                    last_mile_point.model_dump_json() if last_mile_point else None,
                    validation.model_dump_json(),
                    sub.contributor,
                    contributor_id,
                    sub.created_at,
                    None,
                ),
            )
            self._log_change(
                conn,
                action="submission_queued",
                osm_id=sub.osm_id,
                summary=f"Заявка {sub.submission_id} ({sub_type}) на проверке: {'; '.join(validation.reasons)[:120]}",
                contributor=sub.contributor,
                source=(
                    last_mile_point.source
                    if last_mile_point is not None
                    else (passport.meta.source if passport else "web")
                ),
                created_at=now,
            )
        return sub

    def list_pending_submissions(self, status: str | None = "pending_review") -> list[PendingSubmission]:
        with self._conn() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM pending_submissions WHERE status = ? ORDER BY created_at DESC LIMIT 50",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM pending_submissions ORDER BY created_at DESC LIMIT 50"
                ).fetchall()
        out: list[PendingSubmission] = []
        for r in rows:
            sub_type = r["submission_type"] if "submission_type" in r.keys() and r["submission_type"] else "building"
            passport = (
                BuildingPassport.model_validate_json(r["passport_json"])
                if r["passport_json"]
                else None
            )
            lm_pt = (
                LastMilePoint.model_validate_json(r["last_mile_json"])
                if "last_mile_json" in r.keys() and r["last_mile_json"]
                else None
            )
            out.append(
                PendingSubmission(
                    submission_id=r["submission_id"],
                    submission_type=sub_type,
                    osm_id=r["osm_id"],
                    status=r["status"],
                    passport=passport,
                    last_mile_point=lm_pt,
                    validation=ValidationReport.model_validate_json(r["validation_json"]),
                    contributor=r["contributor"],
                    contributor_id=r["contributor_id"] if "contributor_id" in r.keys() else None,
                    created_at=r["created_at"],
                    reviewed_at=r["reviewed_at"],
                )
            )
        return out

    def review_pending_submission(
        self, submission_id: str, approve: bool, reviewer: str = "Комьюнити-модератор"
    ) -> PendingSubmission | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM pending_submissions WHERE submission_id = ?", (submission_id,)
            ).fetchone()
        if not row:
            return None

        sub_type = row["submission_type"] if "submission_type" in row.keys() and row["submission_type"] else "building"
        passport = (
            BuildingPassport.model_validate_json(row["passport_json"])
            if row["passport_json"]
            else None
        )
        lm_pt = (
            LastMilePoint.model_validate_json(row["last_mile_json"])
            if "last_mile_json" in row.keys() and row["last_mile_json"]
            else None
        )
        validation = ValidationReport.model_validate_json(row["validation_json"])
        contributor_id = row["contributor_id"] if "contributor_id" in row.keys() else None
        now = utc_now_iso()
        new_status = "approved" if approve else "rejected"

        if approve:
            validation.status = "verified"
            if sub_type == "building" and passport is not None:
                passport.meta.verification_status = "verified"
                passport.meta.validation = validation
                passport.meta.updated_at = now
                self.save_passport(passport)
            elif sub_type == "last_mile" and lm_pt is not None:
                self.save_existing_last_mile_point(lm_pt, frame_phash=validation.frame_phash)

        if contributor_id:
            self.record_contributor_outcome(
                contributor_id=contributor_id,
                display_name=row["contributor"],
                approved=approve,
            )

        with self._conn() as conn:
            conn.execute(
                "UPDATE pending_submissions SET status = ?, reviewed_at = ? WHERE submission_id = ?",
                (new_status, now, submission_id),
            )
            self._log_change(
                conn,
                action=f"submission_{new_status}",
                osm_id=row["osm_id"],
                summary=f"Заявка {submission_id} ({sub_type}) {'одобрена и опубликована' if approve else 'отклонена'}",
                contributor=reviewer,
                source="moderation",
                created_at=now,
            )

        return PendingSubmission(
            submission_id=submission_id,
            submission_type=sub_type,
            osm_id=row["osm_id"],
            status=new_status,  # type: ignore[arg-type]
            passport=passport,
            last_mile_point=lm_pt,
            validation=validation,
            contributor=row["contributor"],
            contributor_id=contributor_id,
            created_at=row["created_at"],
            reviewed_at=now,
        )

    def save_existing_last_mile_point(
        self, point: LastMilePoint, *, frame_phash: str | None = None
    ) -> LastMilePoint:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO last_mile_points (id, point_json, kind, osm_id, contributor, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (point.id, point.model_dump_json(), point.kind, point.osm_id, point.contributor, point.created_at),
            )
            self._log_change(
                conn,
                action="last_mile_added",
                osm_id=point.osm_id,
                summary=f"Опубликована точка последней мили ({point.kind}): {point.ref or point.note or point.id}",
                contributor=point.contributor,
                source=point.source,
                created_at=utc_now_iso(),
            )
            if frame_phash:
                conn.execute(
                    "INSERT INTO frame_hashes (phash, osm_id, created_at) VALUES (?, ?, ?)",
                    (frame_phash, point.osm_id or point.id, utc_now_iso()),
                )
        return point

    # ---------- Contributor Trust Tiers ----------

    def get_contributor_trust(self, contributor_id: str, display_name: str = "Участник") -> ContributorTrust:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM contributor_trust WHERE contributor_id = ?", (contributor_id,)
            ).fetchone()
        if not row:
            return ContributorTrust(
                contributor_id=contributor_id,
                display_name=display_name,
                approved_count=0,
                rejected_count=0,
                trust_level=0,
                is_banned=False,
                updated_at=utc_now_iso(),
            )
        return ContributorTrust(
            contributor_id=row["contributor_id"],
            display_name=row["display_name"],
            approved_count=int(row["approved_count"]),
            rejected_count=int(row["rejected_count"]),
            trust_level=int(row["trust_level"]),
            is_banned=bool(row["is_banned"]),
            updated_at=row["updated_at"],
        )

    def record_contributor_outcome(
        self, contributor_id: str, display_name: str, approved: bool
    ) -> ContributorTrust:
        cur = self.get_contributor_trust(contributor_id, display_name)
        approved_c = cur.approved_count + (1 if approved else 0)
        rejected_c = cur.rejected_count + (0 if approved else 1)
        trust_lvl = 1 if approved_c >= settings.trusted_approvals_threshold else 0
        is_banned = cur.is_banned or (rejected_c >= 5 and approved_c == 0)
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO contributor_trust
                    (contributor_id, display_name, approved_count, rejected_count, trust_level, is_banned, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(contributor_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    approved_count = excluded.approved_count,
                    rejected_count = excluded.rejected_count,
                    trust_level = excluded.trust_level,
                    is_banned = excluded.is_banned,
                    updated_at = excluded.updated_at
                """,
                (contributor_id, display_name, approved_c, rejected_c, trust_lvl, int(is_banned), now),
            )
        return ContributorTrust(
            contributor_id=contributor_id,
            display_name=display_name,
            approved_count=approved_c,
            rejected_count=rejected_c,
            trust_level=trust_lvl,
            is_banned=is_banned,
            updated_at=now,
        )

    # ---------- Durable Capture Queue ----------

    def enqueue_capture(self, job_id: str, contributor_id: str, payload: dict[str, Any]) -> int:
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO capture_queue (job_id, payload_json, contributor_id, state, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', ?, ?)
                """,
                (job_id, json.dumps(payload, ensure_ascii=False), contributor_id, now, now),
            )
            pos = conn.execute(
                "SELECT COUNT(*) AS c FROM capture_queue WHERE state IN ('queued', 'running')"
            ).fetchone()["c"]
        return int(pos)

    def count_active_queued_for_user(self, contributor_id: str) -> int:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM capture_queue WHERE contributor_id = ? AND state IN ('queued', 'running')",
                (contributor_id,),
            ).fetchone()
        return int(row["c"]) if row else 0

    def claim_next_queued_capture(self) -> tuple[str, dict[str, Any]] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT job_id, payload_json FROM capture_queue WHERE state = 'queued' ORDER BY rowid ASC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE capture_queue SET state = 'running', updated_at = ? WHERE job_id = ?",
                (utc_now_iso(), row["job_id"]),
            )
            return str(row["job_id"]), json.loads(row["payload_json"])

    def complete_queued_capture(self, job_id: str, state: str = "done") -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE capture_queue SET state = ?, updated_at = ? WHERE job_id = ?",
                (state, utc_now_iso(), job_id),
            )

    def recover_stuck_queue_items(self) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE capture_queue SET state = 'queued', updated_at = ? WHERE state = 'running'",
                (utc_now_iso(),),
            )
            return cur.rowcount

    def queue_stats(self) -> dict[str, int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT state, COUNT(*) AS c FROM capture_queue GROUP BY state"
            ).fetchall()
        counts = {r["state"]: int(r["c"]) for r in rows}
        return {
            "queued": counts.get("queued", 0),
            "running": counts.get("running", 0),
            "done": counts.get("done", 0),
        }

    def add_last_mile_point(self, payload: LastMilePointCreate) -> LastMilePoint:
        osm_id = (payload.osm_id or "").strip() or None
        if not osm_id:
            nearest = self.find_nearest_buildings(payload.lat, payload.lon, limit=1)
            if nearest and nearest[0]["distance_m"] <= 70.0:
                osm_id = nearest[0]["osm_id"]

        now = utc_now_iso()
        point = LastMilePoint(
            id=f"lm_{uuid.uuid4().hex[:10]}",
            kind=payload.kind,
            lat=round(payload.lat, 6),
            lon=round(payload.lon, 6),
            osm_id=osm_id,
            ref=payload.ref.strip(),
            flats=(payload.flats or "").strip() or None,
            access=payload.access,
            side=payload.side,
            has_ramp=payload.has_ramp,
            note=(payload.note or "").strip() or None,
            contributor=payload.contributor.strip() or "Житель Астаны",
            created_at=now,
        )

        kind_ru = {
            "entrance": "подъезд",
            "barrier": "шлагбаум/ворота",
            "dropoff": "точка высадки авто",
            "passage": "пеший проход/калитка",
            "business_entry": "вход в организацию",
            "driveway_note": "заезд/проезд/дорога",
        }[point.kind]
        ref_part = f" «{point.ref}»" if point.ref else ""
        flats_part = f" (кв. {point.flats})" if point.flats else ""

        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO last_mile_points (id, point_json, kind, osm_id, contributor, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (point.id, point.model_dump_json(), point.kind, point.osm_id, point.contributor, point.created_at),
            )
            self._log_change(
                conn,
                action="last_mile_added",
                osm_id=point.osm_id,
                summary=f"Добавлена точка: {kind_ru}{ref_part}{flats_part} [{point.access}]",
                contributor=point.contributor,
                source="community_pin",
                created_at=point.created_at,
            )
        return point

    def list_last_mile_points(self, osm_id: str | None = None) -> list[LastMilePoint]:
        with self._conn() as conn:
            if osm_id:
                rows = conn.execute(
                    "SELECT point_json FROM last_mile_points WHERE osm_id = ? ORDER BY created_at DESC",
                    (osm_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT point_json FROM last_mile_points ORDER BY created_at DESC"
                ).fetchall()
        return [LastMilePoint.model_validate_json(r["point_json"]) for r in rows]

    def list_changelog(self, limit: int = 40) -> list[ChangelogEntry]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, action, osm_id, summary, contributor, source, created_at "
                "FROM changelog ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [ChangelogEntry(**dict(r)) for r in rows]

    def save_job(self, job: CaptureJobStatus) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO jobs (job_id, status_json, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status_json = excluded.status_json,
                    updated_at = excluded.updated_at
                """,
                (job.job_id, job.model_dump_json(), job.created_at, job.updated_at),
            )

    def get_job(self, job_id: str) -> CaptureJobStatus | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT status_json FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if not row:
            return None
        return CaptureJobStatus.model_validate_json(row["status_json"])

    def list_jobs(self, limit: int = 20) -> list[CaptureJobStatus]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT status_json FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [CaptureJobStatus.model_validate_json(r["status_json"]) for r in rows]

    def find_nearest_buildings(
        self,
        lat: float,
        lon: float,
        heading: float | None = None,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        passports = self.list_passports()
        scored: list[tuple[float, float, dict[str, Any]]] = []
        for osm_id, feat in self._buildings_by_id.items():
            props = feat["properties"]
            clon, clat = props["centroid"]
            dist_c = haversine_m(lat, lon, clat, clon)
            min_dist = dist_c
            if dist_c < 220.0:
                for vlon, vlat in _iter_outer_vertices(feat["geometry"]):
                    d = haversine_m(lat, lon, vlat, vlon)
                    if d < min_dist:
                        min_dist = d

            bearing = initial_bearing_deg(lat, lon, clat, clon)
            score = min_dist
            if heading is not None:
                diff = angle_diff_deg(heading, bearing)
                if diff <= 45.0:
                    score -= 18.0 * (1.0 - diff / 45.0)
                elif diff > 110.0:
                    score += 25.0

            label = props.get("name") or props.get("address") or osm_id
            scored.append(
                (
                    score,
                    min_dist,
                    {
                        "osm_id": osm_id,
                        "name": props.get("name") or "",
                        "address": props.get("address") or "",
                        "label": label,
                        "distance_m": round(min_dist, 1),
                        "bearing_deg": round(bearing, 1),
                        "centroid": [clon, clat],
                        "is_digitized": osm_id in passports,
                        "levels": passports[osm_id].levels
                        if osm_id in passports
                        else props.get("osm_levels"),
                    },
                )
            )
        scored.sort(key=lambda item: item[0])
        return [item[2] for item in scored[:limit]]

    def search_places(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Courier/taxi search across buildings, entrances (e.g. 'Достык 10 подъезд 2'), and businesses."""
        raw_q = query.strip()
        if not raw_q:
            return []

        # Detect optional entrance number in query: "подъезд 3", "под 3", "п3", "п. 3"
        req_entrance: str | None = None
        m = re.search(r"(?:подъезд|под\.?|п\.?)\s*([0-9а-яa-z]+)", raw_q, flags=re.IGNORECASE)
        if m:
            req_entrance = m.group(1).strip()
            raw_q = (raw_q[: m.start()] + " " + raw_q[m.end() :]).strip()

        norm_q = normalize_search_text(raw_q)
        tokens = [t for t in norm_q.split() if t]
        if not tokens:
            return []

        passports = self.list_passports()
        lm_points = self.list_last_mile_points()
        lm_by_osm: dict[str, list[LastMilePoint]] = {}
        for pt in lm_points:
            if pt.osm_id:
                lm_by_osm.setdefault(pt.osm_id, []).append(pt)

        results: list[tuple[int, dict[str, Any]]] = []

        # 1. Search buildings + their passports + exact entrances/dropoffs
        for osm_id, feat in self._buildings_by_id.items():
            props = feat["properties"]
            p = passports.get(osm_id)
            pts = lm_by_osm.get(osm_id, [])

            signage_names = " ".join(s.name for s in p.ground_floor.signage) if p else ""
            biz_pin_names = " ".join(pt.ref for pt in pts if pt.kind == "business_entry")
            haystack = normalize_search_text(
                " ".join(
                    [
                        props.get("name") or "",
                        p.name or "" if p else "",
                        props.get("address") or "",
                        props.get("street") or "",
                        props.get("housenumber") or "",
                        signage_names,
                        biz_pin_names,
                    ]
                )
            )
            if not all(tok in haystack for tok in tokens):
                continue

            score = 100
            if norm_q in normalize_search_text(props.get("address") or ""):
                score += 40
            if norm_q in normalize_search_text((p.name if p else "") or props.get("name") or ""):
                score += 35
            if p:
                score += 15

            target_coord = list(props["centroid"])
            matched_entrance: dict[str, Any] | None = None
            dropoff_pt = next((pt for pt in pts if pt.kind == "dropoff"), None)
            barrier_count = sum(1 for pt in pts if pt.kind == "barrier") + (
                len(p.logistics.barriers) if p else 0
            )

            if req_entrance:
                ent_pin = next(
                    (
                        pt
                        for pt in pts
                        if pt.kind == "entrance" and pt.ref.lower() == req_entrance.lower()
                    ),
                    None,
                )
                if ent_pin:
                    target_coord = [ent_pin.lon, ent_pin.lat]
                    matched_entrance = {
                        "ref": ent_pin.ref,
                        "flats": ent_pin.flats,
                        "side": ent_pin.side,
                        "exact": True,
                    }
                    score += 50

            display = (p.name if p and p.name else None) or props.get("name") or props.get("address") or osm_id
            subtitle = props.get("address") or osm_id
            if matched_entrance:
                flats_s = f" (кв. {matched_entrance['flats']})" if matched_entrance.get("flats") else ""
                subtitle += f" · Подъезд {matched_entrance['ref']}{flats_s}"
            elif req_entrance:
                subtitle += f" · Подъезд {req_entrance} (точка ещё не отмечена)"

            results.append(
                (
                    score,
                    {
                        "type": "building",
                        "osm_id": osm_id,
                        "title": display,
                        "subtitle": subtitle,
                        "coordinates": target_coord,
                        "dropoff_coordinates": [dropoff_pt.lon, dropoff_pt.lat] if dropoff_pt else None,
                        "dropoff_note": (dropoff_pt.note if dropoff_pt else None)
                        or (p.logistics.dropoff_note if p else None),
                        "barrier_warning": barrier_count > 0,
                        "is_digitized": bool(p),
                        "matched_entrance": matched_entrance,
                    },
                )
            )

        # 2. Search OSM POIs (shops/cafes/banks)
        for poi in self._pois_fc.get("features", []):
            pprops = poi["properties"]
            hay = normalize_search_text(f"{pprops.get('name', '')} {pprops.get('category', '')}")
            if not all(tok in hay for tok in tokens):
                continue
            results.append(
                (
                    70,
                    {
                        "type": "poi",
                        "osm_id": pprops.get("osm_id"),
                        "title": pprops.get("name") or pprops.get("category"),
                        "subtitle": f"Организация ({pprops.get('category', 'poi')}) · OSM",
                        "coordinates": poi["geometry"]["coordinates"],
                        "dropoff_coordinates": None,
                        "dropoff_note": None,
                        "barrier_warning": False,
                        "is_digitized": False,
                        "matched_entrance": None,
                    },
                )
            )

        results.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in results[:limit]]

    def get_merged_buildings_geojson(self) -> dict[str, Any]:
        passports = self.list_passports()
        lm_points = self.list_last_mile_points()
        lm_by_osm: dict[str, list[LastMilePoint]] = {}
        for pt in lm_points:
            if pt.osm_id:
                lm_by_osm.setdefault(pt.osm_id, []).append(pt)

        features: list[dict[str, Any]] = []

        for feat in self._buildings_fc.get("features", []):
            osm_id = feat["properties"]["osm_id"]
            base_props = dict(feat["properties"])
            p = passports.get(osm_id)
            pts = lm_by_osm.get(osm_id, [])
            exact_entrances = [pt for pt in pts if pt.kind == "entrance"]

            if p:
                height_m = round(float(p.height_m), 1)
                gf_h = round(min(float(p.ground_floor.height_m), max(2.8, height_m * 0.4)), 1)
                if height_m <= gf_h + 1.2:
                    gf_h = 0.0
                base_props.update(
                    {
                        "is_digitized": True,
                        "display_name": p.name or base_props.get("name") or base_props.get("address") or osm_id,
                        "render_height": height_m,
                        "render_levels": p.levels,
                        "ground_height": gf_h,
                        "ground_color": p.ground_floor.color,
                        "has_commercial": p.ground_floor.has_commercial,
                        "facade_color": p.facade.primary_color,
                        "facade_accent": p.facade.accent_color,
                        "facade_material": p.facade.material,
                        "window_style": p.facade.window_style,
                        "roof_color": p.facade.roof_color,
                        "balconies": p.facade.balconies,
                        "entrances_count": max(len(p.logistics.entrances), len(exact_entrances)),
                        "signage_count": len(p.ground_floor.signage),
                        "contributor": p.meta.contributor,
                        "updated_at": p.meta.updated_at,
                        "preview_url": p.meta.preview_url,
                        "card_url": p.meta.card_url,
                        "passport": p.model_dump(),
                        "last_mile_points": [pt.model_dump() for pt in pts],
                    }
                )
            else:
                osm_h = float(base_props.get("osm_height") or 12.0)
                base_props.update(
                    {
                        "is_digitized": False,
                        "display_name": base_props.get("name") or base_props.get("address") or osm_id,
                        "render_height": osm_h,
                        "render_levels": base_props.get("osm_levels") or max(1, round(osm_h / 3.2)),
                        "ground_height": 0.0,
                        "ground_color": "#475569",
                        "has_commercial": False,
                        "facade_color": "#64748B",
                        "facade_accent": "#475569",
                        "facade_material": "concrete",
                        "window_style": "grid",
                        "roof_color": "#526071",
                        "balconies": False,
                        "entrances_count": len(exact_entrances),
                        "signage_count": 0,
                        "contributor": "",
                        "updated_at": "",
                        "preview_url": None,
                        "card_url": None,
                        "passport": None,
                        "last_mile_points": [pt.model_dump() for pt in pts],
                    }
                )

            features.append(
                {
                    "type": "Feature",
                    "id": osm_id,
                    "geometry": feat["geometry"],
                    "properties": base_props,
                }
            )

        return {
            "type": "FeatureCollection",
            "metadata": {
                **self._buildings_fc.get("metadata", {}),
                "digitized_count": len(passports),
                "last_mile_points_count": len(lm_points),
            },
            "features": features,
        }

    def get_merged_layer_geojson(self, layer_name: str) -> dict[str, Any]:
        passports = self.list_passports()
        lm_points = self.list_last_mile_points()

        if layer_name == "ways":
            return self._ways_fc

        if layer_name == "last_mile":
            features = [
                {
                    "type": "Feature",
                    "id": pt.id,
                    "geometry": {"type": "Point", "coordinates": [pt.lon, pt.lat]},
                    "properties": pt.model_dump(),
                }
                for pt in lm_points
            ]
            return {"type": "FeatureCollection", "features": features}

        if layer_name == "entrances":
            features = list(self._entrances_fc.get("features", []))
            exact_osms: set[str] = set()
            for pt in lm_points:
                if pt.kind == "entrance":
                    if pt.osm_id:
                        exact_osms.add(pt.osm_id)
                    features.append(
                        {
                            "type": "Feature",
                            "id": pt.id,
                            "geometry": {"type": "Point", "coordinates": [pt.lon, pt.lat]},
                            "properties": {
                                "osm_id": pt.osm_id or "",
                                "entrance": "staircase",
                                "ref": pt.ref or "?",
                                "flats": pt.flats or "",
                                "side": pt.side,
                                "access": pt.access,
                                "note": pt.note or "",
                                "source": "opengiskz_exact",
                            },
                        }
                    )
            for osm_id, p in passports.items():
                if osm_id in exact_osms:
                    continue
                bldg = self._buildings_by_id.get(osm_id)
                if not bldg:
                    continue
                clon, clat = bldg["properties"]["centroid"]
                for idx, ent in enumerate(p.logistics.entrances):
                    elon = ent.lon if ent.lon is not None else clon + (idx - 0.5) * 0.00012
                    elat = ent.lat if ent.lat is not None else clat - 0.00009
                    features.append(
                        {
                            "type": "Feature",
                            "id": f"passport:{osm_id}:ent:{idx}",
                            "geometry": {"type": "Point", "coordinates": [elon, elat]},
                            "properties": {
                                "osm_id": osm_id,
                                "entrance": "main",
                                "ref": ent.number,
                                "side": ent.side,
                                "source": "opengiskz",
                            },
                        }
                    )
            return {"type": "FeatureCollection", "features": features}

        if layer_name == "barriers":
            features = list(self._barriers_fc.get("features", []))
            for pt in lm_points:
                if pt.kind == "barrier":
                    features.append(
                        {
                            "type": "Feature",
                            "id": pt.id,
                            "geometry": {"type": "Point", "coordinates": [pt.lon, pt.lat]},
                            "properties": {
                                "osm_id": pt.osm_id or "",
                                "barrier": "lift_gate",
                                "access": pt.access,
                                "name": pt.ref or "Шлагбаум",
                                "note": pt.note or "",
                                "source": "opengiskz_exact",
                            },
                        }
                    )
            return {"type": "FeatureCollection", "features": features}

        if layer_name == "pois":
            features = list(self._pois_fc.get("features", []))
            for pt in lm_points:
                if pt.kind == "business_entry":
                    features.append(
                        {
                            "type": "Feature",
                            "id": pt.id,
                            "geometry": {"type": "Point", "coordinates": [pt.lon, pt.lat]},
                            "properties": {
                                "osm_id": pt.osm_id or "",
                                "name": pt.ref or "Вход в организацию",
                                "category": "business_entry",
                                "note": pt.note or "",
                                "source": "opengiskz_exact",
                            },
                        }
                    )
            for osm_id, p in passports.items():
                bldg = self._buildings_by_id.get(osm_id)
                if not bldg:
                    continue
                clon, clat = bldg["properties"]["centroid"]
                for idx, sig in enumerate(p.ground_floor.signage):
                    features.append(
                        {
                            "type": "Feature",
                            "id": f"passport:{osm_id}:sig:{idx}",
                            "geometry": {
                                "type": "Point",
                                "coordinates": [clon + idx * 0.00008, clat + 0.00006],
                            },
                            "properties": {
                                "osm_id": osm_id,
                                "name": sig.name,
                                "category": sig.category,
                                "source": "opengiskz",
                            },
                        }
                    )
            return {"type": "FeatureCollection", "features": features}

        raise KeyError(f"Unknown layer: {layer_name}")

    def export_open_geojson(self) -> dict[str, Any]:
        """Full open-data export (ODbL-1.0 / CC0-1.0) without registration or lock-in."""
        passports = self.list_passports()
        lm_points = self.list_last_mile_points()

        features: list[dict[str, Any]] = []
        for osm_id, p in passports.items():
            bldg = self._buildings_by_id.get(osm_id)
            if not bldg:
                continue
            features.append(
                {
                    "type": "Feature",
                    "id": osm_id,
                    "geometry": bldg["geometry"],
                    "properties": {
                        "feature_class": "building_passport",
                        "osm_id": osm_id,
                        "address": bldg["properties"].get("address", ""),
                        **p.model_dump(),
                    },
                }
            )
        for pt in lm_points:
            features.append(
                {
                    "type": "Feature",
                    "id": pt.id,
                    "geometry": {"type": "Point", "coordinates": [pt.lon, pt.lat]},
                    "properties": {
                        "feature_class": "last_mile_point",
                        **pt.model_dump(),
                    },
                }
            )

        return {
            "type": "FeatureCollection",
            "metadata": {
                "project": "OpenGISKZ",
                "city": "Astana",
                "area": "Left Bank Showcase 2x2 km",
                "exported_at": utc_now_iso(),
                "license": "ODbL-1.0 (OSM-derived) / CC0-1.0 (original metadata)",
                "pledge": "Feel free to use for taxi, delivery, routing, research, or mirrors.",
                "passports_count": len(passports),
                "last_mile_points_count": len(lm_points),
            },
            "features": features,
        }

    def export_osm_change_xml(self) -> str:
        """Export community last-mile points as valid OsmChange 0.6 (.osc) XML for JOSM / OpenStreetMap."""
        lm_points = self.list_last_mile_points()
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<osmChange version="0.6" generator="OpenGISKZ 0.1 (ODbL-1.0)">',
            "  <create>",
        ]

        neg_id = -1
        for pt in lm_points:
            tags: dict[str, str] = {
                "source": "OpenGISKZ",
                "source:contributor": pt.contributor,
            }
            if pt.kind == "entrance":
                tags["entrance"] = "staircase"
                if pt.ref:
                    tags["ref"] = pt.ref
                if pt.flats:
                    tags["addr:flats"] = pt.flats
                if pt.has_ramp is True:
                    tags["wheelchair"] = "yes"
                elif pt.has_ramp is False:
                    tags["wheelchair"] = "no"
                if pt.side != "unknown":
                    tags["opengiskz:side"] = pt.side
            elif pt.kind == "barrier":
                tags["barrier"] = "lift_gate"
                tags["access"] = "private" if pt.access in {"private", "no_cars"} else pt.access
                if pt.access == "delivery_ok":
                    tags["delivery"] = "yes"
                    tags["taxi"] = "yes"
                if pt.ref:
                    tags["name"] = pt.ref
            elif pt.kind == "passage":
                tags["entrance"] = "yes"
                tags["foot"] = "yes"
                tags["motor_vehicle"] = "no"
                if pt.ref:
                    tags["description"] = pt.ref
            elif pt.kind == "business_entry":
                tags["entrance"] = "shop"
                if pt.ref:
                    tags["name"] = pt.ref
            elif pt.kind == "dropoff":
                tags["amenity"] = "taxi"
                tags["opengiskz:role"] = "dropoff"
                if pt.ref:
                    tags["description"] = pt.ref
            elif pt.kind == "driveway_note":
                if pt.access == "blocked":
                    tags["barrier"] = "block"
                    tags["motor_vehicle"] = "no"
                else:
                    tags["opengiskz:role"] = "driveway_note"
                    tags["access"] = pt.access
                if pt.ref:
                    tags["description"] = pt.ref

            if pt.note:
                tags["note"] = pt.note
            if pt.osm_id:
                tags["opengiskz:building"] = pt.osm_id

            lines.append(f'    <node id="{neg_id}" lat="{pt.lat:.6f}" lon="{pt.lon:.6f}" version="0">')
            for k, v in tags.items():
                lines.append(f'      <tag k="{xml_escape(k)}" v="{xml_escape(str(v))}"/>')
            lines.append("    </node>")
            neg_id -= 1

        lines.extend(["  </create>", "</osmChange>"])
        return "\n".join(lines) + "\n"

    def get_stats(self) -> dict[str, Any]:
        passports = self.list_passports()
        lm_points = self.list_last_mile_points()
        total = len(self._buildings_by_id)
        digitized = len(passports)
        osm_with_height = sum(
            1 for f in self._buildings_by_id.values() if f["properties"].get("has_osm_height")
        )
        osm_with_facade = sum(
            1 for f in self._buildings_by_id.values() if f["properties"].get("has_osm_facade")
        )
        exact_entrances = sum(1 for pt in lm_points if pt.kind == "entrance")
        exact_barriers = sum(1 for pt in lm_points if pt.kind == "barrier")
        exact_dropoffs = sum(1 for pt in lm_points if pt.kind == "dropoff")
        exact_passages = sum(1 for pt in lm_points if pt.kind == "passage")
        exact_biz = sum(1 for pt in lm_points if pt.kind == "business_entry")

        added_entrances = exact_entrances + sum(len(p.logistics.entrances) for p in passports.values())
        added_signage = exact_biz + sum(len(p.ground_floor.signage) for p in passports.values())
        added_barriers = exact_barriers + sum(len(p.logistics.barriers) for p in passports.values())

        recent = []
        for p in list(passports.values())[:10]:
            bldg = self._buildings_by_id.get(p.osm_id)
            props = bldg["properties"] if bldg else {}
            recent.append(
                {
                    "osm_id": p.osm_id,
                    "name": p.name or props.get("name") or props.get("address") or p.osm_id,
                    "address": props.get("address") or p.meta.detected_address or "",
                    "levels": p.levels,
                    "facade_color": p.facade.primary_color,
                    "contributor": p.meta.contributor,
                    "source": p.meta.source,
                    "updated_at": p.meta.updated_at,
                    "card_url": p.meta.card_url,
                    "centroid": props.get("centroid"),
                }
            )

        return {
            "area": "Астана · Левый берег (2×2 км)",
            "total_buildings": total,
            "digitized_buildings": digitized,
            "coverage_pct": round(100.0 * digitized / max(1, total), 1),
            "osm_baseline": {
                "with_height": osm_with_height,
                "with_facade": osm_with_facade,
                "entrances": len(self._entrances_fc.get("features", [])),
                "barriers": len(self._barriers_fc.get("features", [])),
                "pois": len(self._pois_fc.get("features", [])),
                "ways": len(self._ways_fc.get("features", [])),
            },
            "community_added": {
                "entrances": added_entrances,
                "exact_entrances": exact_entrances,
                "dropoffs": exact_dropoffs,
                "passages": exact_passages,
                "signage": added_signage,
                "barriers": added_barriers,
                "total_last_mile_points": len(lm_points),
            },
            "recent_captures": recent,
        }


store = Store()
