from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / "backend" / ".env"), str(PROJECT_ROOT / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    vlm_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    openrouter_api_key: str = ""
    openrouter_model: str = "google/gemini-2.5-flash"

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Open routing engine (OSRM public demo by default; swap to local OSRM/Valhalla in production)
    osrm_base_url: str = "https://router.project-osrm.org"

    # Security, anti-spam & wallet protection
    max_upload_mb: int = 30
    max_video_duration_sec: int = 35
    max_captures_per_ip_per_hour: int = 20
    max_pins_per_ip_per_hour: int = 60
    max_queued_per_user: int = 4
    worker_concurrency: int = 2
    max_daily_vlm_calls: int = 200
    admin_token: str = ""  # Optional token for moderation/rollback in public deploy
    trusted_approvals_threshold: int = 3  # Approvals needed to auto-publish without moderation

    data_dir: Path = DATA_DIR
    db_path: Path = DATA_DIR / "opengiskz.db"
    uploads_dir: Path = DATA_DIR / "uploads"
    cards_dir: Path = DATA_DIR / "cards"

    def active_vlm_mode(self) -> str:
        provider = self.vlm_provider.lower().strip()
        if provider == "gemini" and self.gemini_api_key:
            return f"gemini:{self.gemini_model}"
        if provider == "openai" and self.openai_api_key:
            return f"openai:{self.openai_model}"
        if provider == "openrouter" and self.openrouter_api_key:
            return f"openrouter:{self.openrouter_model}"
        return "local_color_fallback"


settings = Settings()
