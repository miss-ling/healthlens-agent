from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path

try:
    import psycopg
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "缺少 psycopg，请先执行：pip install -r requirements-optional.txt"
    ) from exc


POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS patients (
    patient_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone_hash TEXT NOT NULL UNIQUE,
    phone_masked TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_login_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patient_sessions (
    token_hash TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    filename TEXT NOT NULL,
    abnormal_count INTEGER NOT NULL,
    attention_count INTEGER NOT NULL,
    review_status TEXT NOT NULL,
    review_reason TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    workflow_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    report_id TEXT NOT NULL,
    error TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_audit (
    audit_id BIGSERIAL PRIMARY KEY,
    report_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    decision TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reports_owner_created
ON reports(owner_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_workflow_owner_started
ON workflow_runs(owner_id, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_patient_sessions_expiry
ON patient_sessions(expires_at);
"""


def migrate(source_path: Path, database_url: str) -> dict[str, int]:
    source = sqlite3.connect(source_path)
    source.row_factory = sqlite3.Row
    counts: dict[str, int] = {}
    with psycopg.connect(database_url) as target:
        with target.cursor() as cursor:
            cursor.execute(POSTGRES_SCHEMA)
            counts["patients"] = copy_patients(source, cursor)
            counts["patient_sessions"] = copy_sessions(source, cursor)
            counts["reports"] = copy_reports(source, cursor)
            counts["workflow_runs"] = copy_workflows(source, cursor)
            counts["review_audit"] = copy_reviews(source, cursor)
    source.close()
    return counts


def copy_patients(source: sqlite3.Connection, cursor) -> int:
    rows = source.execute(
        """
        SELECT patient_id, name, phone_hash, phone_masked, created_at, last_login_at
        FROM patients
        """
    ).fetchall()
    cursor.executemany(
        """
        INSERT INTO patients (
            patient_id, name, phone_hash, phone_masked, created_at, last_login_at
        ) VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT(patient_id) DO UPDATE SET
            name = EXCLUDED.name,
            phone_hash = EXCLUDED.phone_hash,
            phone_masked = EXCLUDED.phone_masked,
            last_login_at = EXCLUDED.last_login_at
        """,
        [tuple(row) for row in rows],
    )
    return len(rows)


def copy_sessions(source: sqlite3.Connection, cursor) -> int:
    rows = source.execute(
        """
        SELECT token_hash, patient_id, created_at, expires_at
        FROM patient_sessions
        """
    ).fetchall()
    cursor.executemany(
        """
        INSERT INTO patient_sessions (
            token_hash, patient_id, created_at, expires_at
        ) VALUES (%s, %s, %s, %s)
        ON CONFLICT(token_hash) DO UPDATE SET
            expires_at = EXCLUDED.expires_at
        """,
        [tuple(row) for row in rows],
    )
    return len(rows)


def copy_reports(source: sqlite3.Connection, cursor) -> int:
    rows = source.execute(
        """
        SELECT report_id, owner_id, workflow_id, created_at, filename,
               abnormal_count, attention_count, review_status,
               review_reason, payload_json
        FROM reports
        """
    ).fetchall()
    cursor.executemany(
        """
        INSERT INTO reports (
            report_id, owner_id, workflow_id, created_at, filename,
            abnormal_count, attention_count, review_status,
            review_reason, payload_json
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT(report_id) DO UPDATE SET
            filename = EXCLUDED.filename,
            abnormal_count = EXCLUDED.abnormal_count,
            attention_count = EXCLUDED.attention_count,
            review_status = EXCLUDED.review_status,
            review_reason = EXCLUDED.review_reason,
            payload_json = EXCLUDED.payload_json
        """,
        [tuple(row) for row in rows],
    )
    return len(rows)


def copy_workflows(source: sqlite3.Connection, cursor) -> int:
    rows = source.execute(
        """
        SELECT workflow_id, owner_id, status, started_at, completed_at,
               report_id, error
        FROM workflow_runs
        """
    ).fetchall()
    cursor.executemany(
        """
        INSERT INTO workflow_runs (
            workflow_id, owner_id, status, started_at, completed_at,
            report_id, error
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT(workflow_id) DO UPDATE SET
            status = EXCLUDED.status,
            completed_at = EXCLUDED.completed_at,
            report_id = EXCLUDED.report_id,
            error = EXCLUDED.error
        """,
        [tuple(row) for row in rows],
    )
    return len(rows)


def copy_reviews(source: sqlite3.Connection, cursor) -> int:
    rows = source.execute(
        """
        SELECT report_id, owner_id, reviewer, decision, note, created_at
        FROM review_audit
        """
    ).fetchall()
    cursor.executemany(
        """
        INSERT INTO review_audit (
            report_id, owner_id, reviewer, decision, note, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s)
        """,
        [tuple(row) for row in rows],
    )
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate HealthLens SQLite data into PostgreSQL."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("data/healthlens.db"),
    )
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", ""),
    )
    args = parser.parse_args()
    if not args.database_url:
        raise SystemExit("请通过 --database-url 或 DATABASE_URL 提供 PostgreSQL 地址")
    if not args.source.exists():
        raise SystemExit(f"SQLite 文件不存在：{args.source}")
    counts = migrate(args.source, args.database_url)
    print("Migration completed:", ", ".join(f"{key}={value}" for key, value in counts.items()))


if __name__ == "__main__":
    main()
