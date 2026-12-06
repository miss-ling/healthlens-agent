from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
DATABASE_PATH = DATA_DIR / "healthlens.db"
CHECKPOINT_PATH = DATA_DIR / "workflow_checkpoints.db"
SUPPORTED_REPORT_EXTENSIONS = {
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
}


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    app_name: str = "HealthLens Agent"
    app_version: str = "1.3.0"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    max_upload_bytes: int = 15 * 1024 * 1024
    patient_identity_secret: str = "healthlens-local-dev-secret"
    data_encryption_key: str = ""
    session_ttl_hours: int = 12
    session_cookie_secure: bool = False
    database_backend: str = "sqlite"
    database_url: str = ""
    reviewer_token: str = ""
    tool_timeout_seconds: float = 5.0
    use_real_llm: bool = False
    use_paddle_ocr: bool = False
    use_milvus: bool = False
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4.1-mini"
    vision_model: str = "gpt-4o-mini"
    milvus_uri: str = "http://127.0.0.1:19530"
    milvus_token: str = ""
    milvus_collection: str = "medical_knowledge"
    database_path: Path = DATABASE_PATH
    checkpoint_path: Path = CHECKPOINT_PATH
    data_dir: Path = DATA_DIR
    static_dir: Path = STATIC_DIR

    @property
    def real_llm_ready(self) -> bool:
        return self.use_real_llm and bool(self.openai_api_key)

    @property
    def postgres_enabled(self) -> bool:
        return self.database_backend.lower() == "postgres"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        app_host=os.getenv("APP_HOST", "127.0.0.1"),
        app_port=int(os.getenv("APP_PORT", "8000")),
        max_upload_bytes=env_int("MAX_UPLOAD_MB", 15) * 1024 * 1024,
        patient_identity_secret=os.getenv(
            "PATIENT_IDENTITY_SECRET",
            "healthlens-local-dev-secret",
        ),
        data_encryption_key=os.getenv("DATA_ENCRYPTION_KEY", ""),
        session_ttl_hours=env_int("SESSION_TTL_HOURS", 12),
        session_cookie_secure=env_bool("SESSION_COOKIE_SECURE"),
        database_backend=(
            os.getenv("DATABASE_BACKEND")
            or ("postgres" if os.getenv("DATABASE_URL") else "sqlite")
        ),
        database_url=os.getenv("DATABASE_URL", ""),
        reviewer_token=os.getenv("REVIEWER_TOKEN", ""),
        tool_timeout_seconds=float(os.getenv("TOOL_TIMEOUT_SECONDS", "5")),
        use_real_llm=env_bool("USE_REAL_LLM"),
        use_paddle_ocr=env_bool("USE_PADDLE_OCR"),
        use_milvus=env_bool("USE_MILVUS"),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        llm_model=os.getenv("LLM_MODEL", "gpt-4.1-mini"),
        vision_model=os.getenv("VISION_MODEL", "gpt-4o-mini"),
        milvus_uri=os.getenv("MILVUS_URI", "http://127.0.0.1:19530"),
        milvus_token=os.getenv("MILVUS_TOKEN", ""),
        milvus_collection=os.getenv("MILVUS_COLLECTION", "medical_knowledge"),
    )
