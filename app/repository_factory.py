from __future__ import annotations

from app.config import Settings
from app.postgres_storage import PostgresReportRepository
from app.storage import ReportRepository


Repository = ReportRepository | PostgresReportRepository


def create_report_repository(settings: Settings) -> Repository:
    encryption_secret = (
        settings.data_encryption_key or settings.patient_identity_secret
    )
    if settings.postgres_enabled:
        if not settings.database_url:
            raise ValueError("DATABASE_BACKEND=postgres 时必须配置 DATABASE_URL")
        return PostgresReportRepository(
            settings.database_url,
            encryption_secret=encryption_secret,
        )
    return ReportRepository(
        settings.database_path,
        encryption_secret=encryption_secret,
    )
