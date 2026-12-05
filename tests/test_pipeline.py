from __future__ import annotations

import asyncio
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from fastapi import UploadFile

from app.agents import PersistenceAgent
from app.config import Settings
from app.pipeline import HealthLensPipeline
from app.storage import ReportRepository


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.settings = Settings(
            database_path=Path(self.temporary_directory.name) / "test.db"
        )
        self.pipeline = HealthLensPipeline(
            settings=self.settings,
            repository=ReportRepository(self.settings.database_path),
        )
        self.sample_text = (self.settings.data_dir / "sample_report.txt").read_text(
            encoding="utf-8"
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_sample_report_runs_through_langgraph(self):
        result = self.pipeline.analyze_text(self.sample_text, filename="sample-report.txt")

        self.assertIsInstance(self.pipeline.persistence_agent, PersistenceAgent)
        self.assertEqual(result.engine, "langgraph")
        self.assertEqual(len(result.metrics), 12)
        self.assertEqual(result.abnormal_count, 6)
        self.assertEqual(result.attention_count, 1)
        self.assertIn("不构成疾病诊断", result.disclaimer)
        self.assertIn("## 指标明细", result.markdown_report)
        self.assertEqual(
            [step.agent for step in result.agent_trace],
            [
                "ExtractionAgent",
                "KnowledgeAgent",
                "TrendAnalysisAgent",
                "ReportWriterAgent",
                "SafetyAgent",
                "PersistenceAgent",
            ],
        )
        knowledge_trace = result.agent_trace[1]
        self.assertEqual(len(knowledge_trace.tool_calls), 12)
        self.assertTrue(all(call.status == "success" for call in knowledge_trace.tool_calls))

    def test_blood_pressure_keeps_systolic_and_diastolic_values(self):
        result = self.pipeline.analyze_text(self.sample_text, use_history=False)
        blood_pressure = next(
            metric for metric in result.metrics if metric.metric_id == "blood_pressure"
        )

        self.assertEqual(blood_pressure.numeric_value, 138)
        self.assertEqual(blood_pressure.secondary_value, 88)
        self.assertEqual(blood_pressure.status, "high")

    def test_structured_json_report_is_normalized(self):
        content = json.dumps(
            {
                "patient": {
                    "name": "测试用户",
                    "sex": "女",
                    "age": 31,
                    "exam_date": "2026-11-20",
                },
                "metrics": [
                    {
                        "name": "空腹血糖",
                        "value": 7.1,
                        "unit": "mmol/L",
                        "reference_range": "3.9-6.1",
                    },
                    {
                        "name": "血红蛋白",
                        "value": 122,
                        "unit": "g/L",
                        "reference_range": "115-150",
                    },
                ],
            },
            ensure_ascii=False,
        )
        upload = UploadFile(filename="report.json", file=io.BytesIO(content.encode("utf-8")))
        text, warnings = asyncio.run(self.pipeline.parser.parse_upload(upload))
        result = self.pipeline.analyze_text(text, filename="report.json")

        self.assertEqual(warnings, [])
        self.assertEqual(result.patient.name, "测试用户")
        self.assertEqual(len(result.metrics), 2)
        glucose = next(metric for metric in result.metrics if metric.metric_id == "glucose")
        self.assertEqual(glucose.status, "high")

    def test_pdf_text_keeps_page_marker(self):
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 72), "Name: PDF User")
        page.insert_text((72, 100), "Glucose: 7.2 mmol/L Reference 3.9-6.1")
        content = document.tobytes()
        document.close()
        upload = UploadFile(filename="report.pdf", file=io.BytesIO(content))

        text, warnings = asyncio.run(self.pipeline.parser.parse_upload(upload))

        self.assertEqual(warnings, [])
        self.assertIn("【第 1 页】", text)
        self.assertIn("Glucose: 7.2", text)

    def test_recent_report_becomes_trend_baseline(self):
        first = self.pipeline.analyze_text(self.sample_text, filename="first.txt")
        updated_text = self.sample_text.replace(
            "空腹血糖: 6.4 mmol/L",
            "空腹血糖: 6.8 mmol/L",
        )
        second = self.pipeline.analyze_text(updated_text, filename="second.txt")
        glucose = next(metric for metric in second.metrics if metric.metric_id == "glucose")

        self.assertNotEqual(first.report_id, second.report_id)
        self.assertEqual(glucose.previous_value, 6.4)
        self.assertEqual(glucose.trend, "up")
        self.assertGreater(glucose.change_percent or 0, 0)

    def test_reports_are_persisted_and_queryable(self):
        result = self.pipeline.analyze_text(self.sample_text, filename="persisted.txt")
        stored = self.pipeline.repository.get(result.report_id)
        summaries = self.pipeline.repository.list_reports()

        self.assertIsNotNone(stored)
        self.assertEqual(stored.report_id, result.report_id)
        self.assertEqual(summaries[0].filename, "persisted.txt")
        self.assertEqual(summaries[0].abnormal_count, 6)

    def test_safety_agent_rewrites_diagnostic_phrasing(self):
        sanitized, notes = self.pipeline.safety_agent.sanitize("已确诊，建议服用相关药物。")

        self.assertNotIn("确诊", sanitized)
        self.assertNotIn("服用", sanitized)
        self.assertEqual(len(notes), 2)


if __name__ == "__main__":
    unittest.main()
