from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg

from app.config import Settings
from app.pipeline import HealthLensPipeline
from app.repository_factory import create_report_repository
from app.storage import ReportRepository


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "")


class RepositoryFactoryTest(unittest.TestCase):
    def test_sqlite_is_used_without_database_url(self):
        with TemporaryDirectory() as directory:
            repository = create_report_repository(
                Settings(database_path=Path(directory) / "factory.db")
            )

        self.assertIsInstance(repository, ReportRepository)

    def test_postgres_requires_database_url(self):
        with self.assertRaisesRegex(ValueError, "DATABASE_URL"):
            create_report_repository(
                Settings(
                    database_backend="postgres",
                    database_url="",
                )
            )


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL is not configured")
class PostgresIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(
            database_backend="postgres",
            database_url=TEST_DATABASE_URL,
            patient_identity_secret="postgres-test-identity",
            data_encryption_key="postgres-test-encryption",
        )
        self.pipeline = HealthLensPipeline(settings=self.settings)
        self._truncate()
        self.sample_text = (self.settings.data_dir / "sample_report.txt").read_text(
            encoding="utf-8"
        )

    def tearDown(self):
        self.pipeline.close()
        self._truncate()

    def _truncate(self):
        with psycopg.connect(TEST_DATABASE_URL) as connection:
            connection.execute(
                """
                TRUNCATE review_audit, workflow_runs, reports,
                         patient_sessions, patients
                """
            )

    def test_postgres_pipeline_persists_and_reads_encrypted_report(self):
        result = self.pipeline.analyze_text(
            self.sample_text,
            filename="postgres-report.txt",
            owner_id="postgres-patient",
        )
        stored = self.pipeline.repository.get(
            result.report_id,
            owner_id="postgres-patient",
        )

        self.assertIsNotNone(stored)
        self.assertEqual(stored.patient.name, "示例用户")
        self.assertEqual(len(stored.metrics), 12)

    def test_postgres_workflow_and_patient_session_are_persisted(self):
        login = self.pipeline.repository.create_patient(
            name="Postgres User",
            phone_hash="phone-hash",
            phone_masked="138****0000",
        )
        self.pipeline.repository.create_session(
            token_hash="token-hash",
            patient_id=login.patient_id,
            expires_at=datetime.now() + timedelta(hours=1),
        )
        result = self.pipeline.analyze_text(
            self.sample_text,
            owner_id=login.patient_id,
        )
        workflow = self.pipeline.repository.get_workflow(
            result.workflow_id,
            owner_id=login.patient_id,
        )

        self.assertIsNotNone(
            self.pipeline.repository.get_patient_by_session(
                "token-hash",
                datetime.now(),
            )
        )
        self.assertEqual(workflow.status, "completed")


if __name__ == "__main__":
    unittest.main()
