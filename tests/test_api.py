from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

import app.api as api_module
from app.config import Settings
from app.pipeline import HealthLensPipeline
from app.storage import ReportRepository


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.settings = Settings(
            database_path=root / "test.db",
            checkpoint_path=root / "checkpoints.db",
        )
        self.pipeline = HealthLensPipeline(
            settings=self.settings,
            repository=ReportRepository(self.settings.database_path),
        )
        self.original_pipeline = api_module.pipeline
        self.original_settings = api_module.settings
        api_module.pipeline = self.pipeline
        api_module.settings = self.settings
        self.client = TestClient(api_module.app)
        self.sample_text = (self.settings.data_dir / "sample_report.txt").read_text(
            encoding="utf-8"
        )

    def tearDown(self):
        api_module.pipeline = self.original_pipeline
        api_module.settings = self.original_settings
        self.pipeline.close()
        self.temporary_directory.cleanup()

    def analyze_for(self, owner_id: str):
        return self.client.post(
            "/api/analyze/text",
            headers={"X-User-ID": owner_id},
            json={
                "text": self.sample_text,
                "filename": f"{owner_id}.txt",
                "use_history": True,
                "allow_demo_history": False,
            },
        )

    def test_api_isolates_reports_by_user_header(self):
        alice = self.analyze_for("alice")
        bob = self.analyze_for("bob")

        self.assertEqual(alice.status_code, 200)
        self.assertEqual(bob.status_code, 200)
        self.assertEqual(
            len(self.client.get("/api/reports", headers={"X-User-ID": "alice"}).json()),
            1,
        )
        self.assertEqual(
            len(self.client.get("/api/reports", headers={"X-User-ID": "bob"}).json()),
            1,
        )

    def test_api_token_is_enforced_when_configured(self):
        api_module.settings = Settings(
            database_path=self.settings.database_path,
            checkpoint_path=self.settings.checkpoint_path,
            api_access_token="test-token",
        )

        unauthorized = self.client.get("/api/reports")
        authorized = self.client.get(
            "/api/reports",
            headers={
                "Authorization": "Bearer test-token",
                "X-User-ID": "alice",
            },
        )

        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(authorized.status_code, 200)

    def test_review_api_requires_reviewer_and_records_decision(self):
        analysis = self.analyze_for("review-user")
        report_id = analysis.json()["report_id"]

        missing_reviewer = self.client.get("/api/reviews")
        queue = self.client.get(
            "/api/reviews",
            headers={"X-Reviewer-ID": "doctor-01"},
        )
        decision = self.client.post(
            f"/api/reviews/{report_id}",
            headers={"X-Reviewer-ID": "doctor-01"},
            json={"decision": "approved", "note": "已复核"},
        )

        self.assertEqual(missing_reviewer.status_code, 401)
        self.assertEqual(queue.status_code, 200)
        self.assertEqual(queue.json()[0]["report_id"], report_id)
        self.assertEqual(decision.status_code, 200)
        self.assertEqual(decision.json()["review_status"], "approved")

    def test_security_headers_and_request_id_are_added(self):
        response = self.client.get(
            "/api/health",
            headers={"X-Request-ID": "request-123"},
        )

        self.assertEqual(response.headers["X-Request-ID"], "request-123")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["Cache-Control"], "no-store")


if __name__ == "__main__":
    unittest.main()
