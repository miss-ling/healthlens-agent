from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from app.models import AnalysisResult, MetricObservation, StoredReportSummary


class ReportRepository:
    def __init__(self, database_path: Path):
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS reports (
                    report_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    abnormal_count INTEGER NOT NULL,
                    attention_count INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reports_created_at
                ON reports(created_at DESC)
                """
            )

    def create_report_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def save(self, result: AnalysisResult, filename: str) -> None:
        payload = result.model_dump_json()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO reports (
                    report_id, created_at, filename, abnormal_count,
                    attention_count, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    result.report_id,
                    result.created_at.isoformat(),
                    filename,
                    result.abnormal_count,
                    result.attention_count,
                    payload,
                ),
            )

    def list_reports(self) -> list[StoredReportSummary]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT report_id, created_at, filename, abnormal_count, attention_count
                FROM reports
                ORDER BY created_at DESC
                LIMIT 50
                """
            ).fetchall()
        return [
            StoredReportSummary(
                report_id=row["report_id"],
                created_at=datetime.fromisoformat(row["created_at"]),
                filename=row["filename"],
                abnormal_count=row["abnormal_count"],
                attention_count=row["attention_count"],
            )
            for row in rows
        ]

    def get(self, report_id: str) -> AnalysisResult | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload_json FROM reports WHERE report_id = ?",
                (report_id,),
            ).fetchone()
        if row is None:
            return None
        return AnalysisResult.model_validate_json(row["payload_json"])

    def get_previous_metrics(
        self,
        history_file: Path,
        exclude_report_id: str | None = None,
    ) -> dict[str, MetricObservation]:
        previous: dict[str, MetricObservation] = {}
        with self._connection() as connection:
            query = "SELECT report_id, payload_json FROM reports ORDER BY created_at DESC LIMIT 20"
            rows = connection.execute(query).fetchall()
        for row in rows:
            if row["report_id"] == exclude_report_id:
                continue
            result = AnalysisResult.model_validate_json(row["payload_json"])
            for metric in result.metrics:
                previous.setdefault(metric.metric_id, metric)
                previous.setdefault(metric.name, metric)

        if previous:
            return previous

        if not history_file.exists():
            return {}
        raw_history = json.loads(history_file.read_text(encoding="utf-8"))
        for name, item in raw_history.items():
            previous[name] = MetricObservation(
                metric_id=name,
                name=name,
                raw_value=str(item.get("value", "")),
                numeric_value=float(item["value"]) if item.get("value") is not None else None,
                unit=item.get("unit", ""),
            )
        return previous
