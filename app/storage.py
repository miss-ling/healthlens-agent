from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from app.crypto import PayloadCipher
from app.models import (
    AnalysisResult,
    MetricObservation,
    PatientAccount,
    ReviewStatus,
    StoredReportSummary,
    WorkflowRunInfo,
)


class ReportRepository:
    def __init__(
        self,
        database_path: Path,
        encryption_secret: str = "healthlens-local-dev-secret",
    ):
        self.database_path = database_path
        self.cipher = PayloadCipher(encryption_secret)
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
                    owner_id TEXT NOT NULL DEFAULT 'local-user',
                    workflow_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    abnormal_count INTEGER NOT NULL,
                    attention_count INTEGER NOT NULL,
                    review_status TEXT NOT NULL DEFAULT 'not_required',
                    review_reason TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL
                )
                """
            )
            self._ensure_column(
                connection,
                "reports",
                "owner_id",
                "TEXT NOT NULL DEFAULT 'local-user'",
            )
            self._ensure_column(
                connection,
                "reports",
                "workflow_id",
                "TEXT NOT NULL DEFAULT ''",
            )
            self._ensure_column(
                connection,
                "reports",
                "review_status",
                "TEXT NOT NULL DEFAULT 'not_required'",
            )
            self._ensure_column(
                connection,
                "reports",
                "review_reason",
                "TEXT NOT NULL DEFAULT ''",
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_reports_owner_created
                ON reports(owner_id, created_at DESC)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS workflow_runs (
                    workflow_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    completed_at TEXT,
                    report_id TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_workflow_owner_started
                ON workflow_runs(owner_id, started_at DESC)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS review_audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    report_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS patients (
                    patient_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    phone_hash TEXT NOT NULL UNIQUE,
                    phone_masked TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_patients_phone_hash
                ON patients(phone_hash)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS patient_sessions (
                    token_hash TEXT PRIMARY KEY,
                    patient_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    FOREIGN KEY(patient_id) REFERENCES patients(patient_id)
                )
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_patient_sessions_expiry
                ON patient_sessions(expires_at)
                """
            )

    @staticmethod
    def _ensure_column(
        connection: sqlite3.Connection,
        table: str,
        column: str,
        definition: str,
    ) -> None:
        existing = {
            row["name"]
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in existing:
            connection.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
            )

    def create_report_id(self) -> str:
        return uuid.uuid4().hex[:12]

    def create_workflow_id(self) -> str:
        return f"wf_{uuid.uuid4().hex[:16]}"

    def create_patient_id(self) -> str:
        return f"pat_{uuid.uuid4().hex[:16]}"

    def get_patient_by_phone_hash(self, phone_hash: str) -> PatientAccount | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT patient_id, name, phone_masked, created_at, last_login_at
                FROM patients
                WHERE phone_hash = ?
                """,
                (phone_hash,),
            ).fetchone()
        return self._patient_from_row(row) if row else None

    def get_patient(self, patient_id: str) -> PatientAccount | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT patient_id, name, phone_masked, created_at, last_login_at
                FROM patients
                WHERE patient_id = ?
                """,
                (patient_id,),
            ).fetchone()
        return self._patient_from_row(row) if row else None

    def create_patient(
        self,
        name: str,
        phone_hash: str,
        phone_masked: str,
    ) -> PatientAccount:
        patient_id = self.create_patient_id()
        now = datetime.now().isoformat()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO patients (
                    patient_id, name, phone_hash, phone_masked,
                    created_at, last_login_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (patient_id, name, phone_hash, phone_masked, now, now),
            )
        return PatientAccount(
            patient_id=patient_id,
            name=name,
            phone_masked=phone_masked,
            created_at=datetime.fromisoformat(now),
            last_login_at=datetime.fromisoformat(now),
        )

    def touch_patient_login(self, patient_id: str) -> PatientAccount | None:
        now = datetime.now().isoformat()
        with self._connection() as connection:
            connection.execute(
                "UPDATE patients SET last_login_at = ? WHERE patient_id = ?",
                (now, patient_id),
            )
        return self.get_patient(patient_id)

    def create_session(
        self,
        token_hash: str,
        patient_id: str,
        expires_at: datetime,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO patient_sessions (
                    token_hash, patient_id, created_at, expires_at
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    token_hash,
                    patient_id,
                    datetime.now().isoformat(),
                    expires_at.isoformat(),
                ),
            )

    def get_patient_by_session(
        self,
        token_hash: str,
        now: datetime,
    ) -> PatientAccount | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT p.patient_id, p.name, p.phone_masked,
                       p.created_at, p.last_login_at
                FROM patient_sessions s
                JOIN patients p ON p.patient_id = s.patient_id
                WHERE s.token_hash = ? AND s.expires_at > ?
                """,
                (token_hash, now.isoformat()),
            ).fetchone()
        return self._patient_from_row(row) if row else None

    def delete_session(self, token_hash: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM patient_sessions WHERE token_hash = ?",
                (token_hash,),
            )

    def purge_expired_sessions(self, now: datetime) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM patient_sessions WHERE expires_at <= ?",
                (now.isoformat(),),
            )

    def save(self, result: AnalysisResult, filename: str) -> None:
        payload = self.cipher.encrypt(result.model_dump_json())
        encrypted_filename = self.cipher.encrypt(filename)
        encrypted_review_reason = self.cipher.encrypt(result.review_reason)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO reports (
                    report_id, owner_id, workflow_id, created_at, filename,
                    abnormal_count, attention_count, review_status,
                    review_reason, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.report_id,
                    result.owner_id,
                    result.workflow_id,
                    result.created_at.isoformat(),
                    encrypted_filename,
                    result.abnormal_count,
                    result.attention_count,
                    result.review_status,
                    encrypted_review_reason,
                    payload,
                ),
            )

    def list_reports(
        self,
        owner_id: str = "local-user",
        limit: int = 50,
    ) -> list[StoredReportSummary]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT report_id, owner_id, workflow_id, created_at, filename,
                       abnormal_count, attention_count, review_status, review_reason
                FROM reports
                WHERE owner_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (owner_id, max(1, min(limit, 100))),
            ).fetchall()
        return [self._summary_from_row(row) for row in rows]

    def get(
        self,
        report_id: str,
        owner_id: str | None = None,
    ) -> AnalysisResult | None:
        query = "SELECT payload_json FROM reports WHERE report_id = ?"
        parameters: list[str] = [report_id]
        if owner_id is not None:
            query += " AND owner_id = ?"
            parameters.append(owner_id)
        with self._connection() as connection:
            row = connection.execute(query, parameters).fetchone()
        if row is None:
            return None
        return AnalysisResult.model_validate_json(
            self.cipher.decrypt(row["payload_json"])
        )

    def get_previous_metrics(
        self,
        history_file: Path,
        owner_id: str = "local-user",
        include_demo_history: bool = False,
        exclude_report_id: str | None = None,
    ) -> dict[str, MetricObservation]:
        previous: dict[str, MetricObservation] = {}
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT report_id, payload_json
                FROM reports
                WHERE owner_id = ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (owner_id,),
            ).fetchall()
        for row in rows:
            if row["report_id"] == exclude_report_id:
                continue
            result = AnalysisResult.model_validate_json(
                self.cipher.decrypt(row["payload_json"])
            )
            for metric in result.metrics:
                previous.setdefault(metric.metric_id, metric)
                previous.setdefault(metric.name, metric)

        if previous or not include_demo_history or not history_file.exists():
            return previous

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

    def create_workflow(self, workflow_id: str, owner_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO workflow_runs (
                    workflow_id, owner_id, status, started_at, completed_at,
                    report_id, error
                ) VALUES (?, ?, 'running', ?, NULL, '', '')
                """,
                (workflow_id, owner_id, datetime.now().isoformat()),
            )

    def complete_workflow(self, workflow_id: str, report_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE workflow_runs
                SET status = 'completed', completed_at = ?, report_id = ?, error = ''
                WHERE workflow_id = ?
                """,
                (datetime.now().isoformat(), report_id, workflow_id),
            )

    def fail_workflow(self, workflow_id: str, error: str) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE workflow_runs
                SET status = 'failed', completed_at = ?, error = ?
                WHERE workflow_id = ?
                """,
                (datetime.now().isoformat(), error[:1000], workflow_id),
            )

    def get_workflow(
        self,
        workflow_id: str,
        owner_id: str,
    ) -> WorkflowRunInfo | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT workflow_id, owner_id, status, started_at, completed_at,
                       report_id, error
                FROM workflow_runs
                WHERE workflow_id = ? AND owner_id = ?
                """,
                (workflow_id, owner_id),
            ).fetchone()
        return self._workflow_from_row(row) if row else None

    def list_workflows(
        self,
        owner_id: str,
        limit: int = 20,
    ) -> list[WorkflowRunInfo]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT workflow_id, owner_id, status, started_at, completed_at,
                       report_id, error
                FROM workflow_runs
                WHERE owner_id = ?
                ORDER BY started_at DESC
                LIMIT ?
                """,
                (owner_id, max(1, min(limit, 100))),
            ).fetchall()
        return [self._workflow_from_row(row) for row in rows]

    def list_reviews(
        self,
        status: ReviewStatus = "pending",
        owner_id: str | None = None,
    ) -> list[StoredReportSummary]:
        query = """
            SELECT report_id, owner_id, workflow_id, created_at, filename,
                   abnormal_count, attention_count, review_status, review_reason
            FROM reports
            WHERE review_status = ?
        """
        parameters: list[str] = [status]
        if owner_id is not None:
            query += " AND owner_id = ?"
            parameters.append(owner_id)
        query += " ORDER BY created_at DESC LIMIT 100"
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._summary_from_row(row) for row in rows]

    def decide_review(
        self,
        report_id: str,
        decision: Literal["approved", "rejected"],
        reviewer: str,
        note: str,
        owner_id: str | None = None,
    ) -> AnalysisResult | None:
        query = "SELECT owner_id, payload_json FROM reports WHERE report_id = ?"
        parameters: list[str] = [report_id]
        if owner_id is not None:
            query += " AND owner_id = ?"
            parameters.append(owner_id)
        with self._connection() as connection:
            row = connection.execute(query, parameters).fetchone()
            if row is None:
                return None
            result = AnalysisResult.model_validate_json(
                self.cipher.decrypt(row["payload_json"])
            )
            result.review_status = decision
            connection.execute(
                """
                UPDATE reports
                SET review_status = ?, payload_json = ?
                WHERE report_id = ?
                """,
                (decision, self.cipher.encrypt(result.model_dump_json()), report_id),
            )
            connection.execute(
                """
                INSERT INTO review_audit (
                    report_id, owner_id, reviewer, decision, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    report_id,
                    row["owner_id"],
                    reviewer,
                    decision,
                    note,
                    datetime.now().isoformat(),
                ),
            )
        return result

    def get_review_audits(
        self,
        report_id: str,
        owner_id: str | None = None,
    ) -> list[dict[str, str]]:
        query = """
            SELECT reviewer, decision, note, created_at
            FROM review_audit
            WHERE report_id = ?
        """
        parameters: list[str] = [report_id]
        if owner_id is not None:
            query += " AND owner_id = ?"
            parameters.append(owner_id)
        query += " ORDER BY created_at ASC"
        with self._connection() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [
            {
                "reviewer": row["reviewer"],
                "decision": row["decision"],
                "note": row["note"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def _summary_from_row(self, row: sqlite3.Row) -> StoredReportSummary:
        return StoredReportSummary(
            report_id=row["report_id"],
            owner_id=row["owner_id"],
            workflow_id=row["workflow_id"],
            created_at=datetime.fromisoformat(row["created_at"]),
            filename=self.cipher.decrypt(row["filename"]),
            abnormal_count=row["abnormal_count"],
            attention_count=row["attention_count"],
            review_status=row["review_status"],
            review_reason=self.cipher.decrypt(row["review_reason"]),
        )

    @staticmethod
    def _workflow_from_row(row: sqlite3.Row) -> WorkflowRunInfo:
        return WorkflowRunInfo(
            workflow_id=row["workflow_id"],
            owner_id=row["owner_id"],
            status=row["status"],
            started_at=datetime.fromisoformat(row["started_at"]),
            completed_at=(
                datetime.fromisoformat(row["completed_at"])
                if row["completed_at"]
                else None
            ),
            report_id=row["report_id"],
            error=row["error"],
        )

    @staticmethod
    def _patient_from_row(row: sqlite3.Row) -> PatientAccount:
        return PatientAccount(
            patient_id=row["patient_id"],
            name=row["name"],
            phone_masked=row["phone_masked"],
            created_at=datetime.fromisoformat(row["created_at"]),
            last_login_at=datetime.fromisoformat(row["last_login_at"]),
        )
