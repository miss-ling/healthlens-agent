from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

import app.api as api_module
from app.auth import PatientAuthService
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
            patient_identity_secret="test-identity-secret",
        )
        self.pipeline = HealthLensPipeline(
            settings=self.settings,
            repository=ReportRepository(self.settings.database_path),
        )
        self.original_pipeline = api_module.pipeline
        self.original_settings = api_module.settings
        self.original_auth_service = api_module.auth_service
        api_module.pipeline = self.pipeline
        api_module.settings = self.settings
        api_module.auth_service = PatientAuthService(
            repository=self.pipeline.repository,
            identity_secret=self.settings.patient_identity_secret,
            session_ttl_hours=self.settings.session_ttl_hours,
        )
        self.client = TestClient(api_module.app)
        self.sample_text = (self.settings.data_dir / "sample_report.txt").read_text(
            encoding="utf-8"
        )

    def tearDown(self):
        api_module.pipeline = self.original_pipeline
        api_module.settings = self.original_settings
        api_module.auth_service = self.original_auth_service
        self.pipeline.close()
        self.temporary_directory.cleanup()

    def login(self, phone: str, name: str):
        return self.client.post(
            "/api/auth/login",
            json={"phone": phone, "name": name},
        )

    def analyze_for(self, token: str, filename: str):
        return self.client.post(
            "/api/analyze/text",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "text": self.sample_text,
                "filename": filename,
                "use_history": True,
                "allow_demo_history": False,
            },
        )

    def test_login_is_required_and_phone_name_identify_patient(self):
        first = self.login("13800138000", "张三")
        second = self.login("13800138000", "张三")
        mismatch = self.login("13800138000", "李四")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(mismatch.status_code, 401)
        self.assertEqual(
            first.json()["patient"]["patient_id"],
            second.json()["patient"]["patient_id"],
        )
        self.assertEqual(first.json()["patient"]["phone_masked"], "138****8000")
        self.assertEqual(self.client.get("/api/reports").status_code, 200)

    def test_unauthorized_request_is_rejected(self):
        response = self.client.get("/api/reports")

        self.assertEqual(response.status_code, 401)
        self.assertIn("WWW-Authenticate", response.headers)

    def test_phone_and_session_token_are_not_stored_as_plaintext(self):
        payload = self.login("13800138005", "陈七").json()
        token = payload["access_token"]
        with sqlite3.connect(self.settings.database_path) as connection:
            patient_row = connection.execute(
                "SELECT phone_hash, phone_masked FROM patients"
            ).fetchone()
            session_row = connection.execute(
                "SELECT token_hash FROM patient_sessions"
            ).fetchone()

        self.assertNotEqual(patient_row[0], "13800138005")
        self.assertEqual(patient_row[1], "138****8005")
        self.assertNotEqual(session_row[0], token)

    def test_reports_are_isolated_by_patient_session(self):
        alice_login = self.login("13800138001", "张三")
        bob_login = self.login("13800138002", "李四")
        alice_token = alice_login.json()["access_token"]
        bob_token = bob_login.json()["access_token"]

        alice = self.analyze_for(alice_token, "alice.txt")
        bob = self.analyze_for(bob_token, "bob.txt")
        alice_reports = self.client.get(
            "/api/reports",
            headers={"Authorization": f"Bearer {alice_token}"},
        ).json()
        bob_reports = self.client.get(
            "/api/reports",
            headers={"Authorization": f"Bearer {bob_token}"},
        ).json()
        cross_access = self.client.get(
            f"/api/reports/{alice.json()['report_id']}",
            headers={"Authorization": f"Bearer {bob_token}"},
        )

        self.assertEqual(alice.status_code, 200)
        self.assertEqual(bob.status_code, 200)
        self.assertEqual(len(alice_reports), 1)
        self.assertEqual(len(bob_reports), 1)
        self.assertEqual(cross_access.status_code, 404)

    def test_sensitive_report_fields_are_encrypted_at_rest(self):
        token = self.login("13800138006", "周八").json()["access_token"]
        result = self.analyze_for(token, "encrypted-report.txt").json()
        with sqlite3.connect(self.settings.database_path) as connection:
            row = connection.execute(
                """
                SELECT filename, review_reason, payload_json
                FROM reports
                WHERE report_id = ?
                """,
                (result["report_id"],),
            ).fetchone()

        self.assertTrue(row[0].startswith("enc:v1:"))
        self.assertTrue(row[1].startswith("enc:v1:"))
        self.assertTrue(row[2].startswith("enc:v1:"))
        self.assertNotIn("周八", row[2])
        self.assertNotIn("空腹血糖", row[2])

    def test_logout_invalidates_session(self):
        token = self.login("13800138003", "王五").json()["access_token"]
        authorization = {"Authorization": f"Bearer {token}"}
        self.assertEqual(
            self.client.get("/api/reports", headers=authorization).status_code,
            200,
        )
        self.client.post("/api/auth/logout", headers=authorization)
        self.assertEqual(
            self.client.get("/api/reports", headers=authorization).status_code,
            401,
        )

    def test_review_api_requires_reviewer_and_records_decision(self):
        token = self.login("13800138004", "赵六").json()["access_token"]
        analysis = self.analyze_for(token, "review-user.txt")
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
