"""Configuration from environment variables (optionally loaded from a local .env).

The .env file is never committed. See .env.example for every variable.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import timedelta, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "sample_data"
STATIC_DIR = ROOT / "static"


def load_dotenv(path: Optional[Path] = None) -> None:
    """Minimal .env loader: KEY=VALUE lines; existing environment wins."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else ROOT / p


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    db_path: Path = ROOT / "data" / "mohalla_run.db"
    utc_offset_hours: float = 5.0          # Pakistan Standard Time, no DST
    parser_mode: str = "auto"              # auto | deterministic | ai
    ai_provider: str = ""                  # anthropic | openai | "" (off)
    ai_model: str = ""
    ai_timeout_s: float = 8.0
    anthropic_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    manifest_publisher: str = "local"      # local | s3 (s3 = Codex integration branch)
    manifest_local_dir: Path = ROOT / "data" / "manifests"
    s3_manifest_bucket: str = ""
    s3_manifest_prefix: str = "manifests/"
    aws_region: str = ""
    outbound_mode: str = "demo"            # demo | whatsapp (whatsapp = Codex integration branch)

    @property
    def tz(self) -> timezone:
        return timezone(timedelta(hours=self.utc_offset_hours))

    def with_overrides(self, **kwargs) -> "Settings":
        return replace(self, **{k: v for k, v in kwargs.items() if v is not None})


def get_settings(**overrides) -> Settings:
    env = os.environ.get
    s = Settings(
        host=env("HOST", "127.0.0.1"),
        port=int(env("PORT", "8000") or 8000),
        db_path=_path(env("DB_PATH", "data/mohalla_run.db") or "data/mohalla_run.db"),
        utc_offset_hours=float(env("SHOP_UTC_OFFSET_HOURS", "5") or 5),
        parser_mode=(env("PARSER_MODE", "auto") or "auto").lower(),
        ai_provider=(env("AI_PARSER_PROVIDER", "") or "").lower(),
        ai_model=env("AI_PARSER_MODEL", "") or "",
        ai_timeout_s=float(env("AI_PARSER_TIMEOUT_S", "8") or 8),
        anthropic_api_key=env("ANTHROPIC_API_KEY", "") or "",
        openai_api_key=env("OPENAI_API_KEY", "") or "",
        openai_base_url=env("OPENAI_BASE_URL", "https://api.openai.com/v1") or "https://api.openai.com/v1",
        manifest_publisher=(env("MANIFEST_PUBLISHER", "local") or "local").lower(),
        manifest_local_dir=_path(env("MANIFEST_LOCAL_DIR", "data/manifests") or "data/manifests"),
        s3_manifest_bucket=env("S3_MANIFEST_BUCKET", "") or "",
        s3_manifest_prefix=env("S3_MANIFEST_PREFIX", "manifests/") or "manifests/",
        aws_region=env("AWS_REGION", "") or "",
        outbound_mode=(env("OUTBOUND_MODE", "demo") or "demo").lower(),
    )
    return s.with_overrides(**overrides)
