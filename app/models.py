from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


MetricStatus = Literal["low", "normal", "high", "unknown"]
TrendDirection = Literal["up", "down", "stable", "new", "unavailable"]
TraceStatus = Literal["completed", "warning", "fallback"]


class PatientInfo(BaseModel):
    name: str = "未填写"
    sex: str = "未填写"
    age: int | None = None
    exam_date: str = ""


class MetricObservation(BaseModel):
    metric_id: str
    name: str
    raw_value: str
    numeric_value: float | None = None
    secondary_value: float | None = None
    unit: str = ""
    reference_text: str = ""
    status: MetricStatus = "unknown"
    severity: Literal["attention", "watch", "normal", "unknown"] = "unknown"
    trend: TrendDirection = "unavailable"
    previous_value: float | None = None
    secondary_previous_value: float | None = None
    change_percent: float | None = None
    secondary_change_percent: float | None = None
    explanation: str = ""
    possible_factors: list[str] = Field(default_factory=list)
    follow_up: str = ""
    sources: list[str] = Field(default_factory=list)


class ToolCallRecord(BaseModel):
    tool_name: str
    status: Literal["success", "error", "skipped"] = "success"
    arguments: dict[str, Any] = Field(default_factory=dict)
    observation: str = ""


class AgentTraceStep(BaseModel):
    agent: str
    action: str
    status: TraceStatus = "completed"
    detail: str = ""
    duration_ms: int = 0
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)


class AnalyzeTextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500_000)
    filename: str = Field(default="manual-report.txt", max_length=255)
    use_history: bool = True


class AnalysisResult(BaseModel):
    report_id: str
    created_at: datetime = Field(default_factory=datetime.now)
    patient: PatientInfo
    metrics: list[MetricObservation]
    abnormal_count: int
    attention_count: int
    overall_summary: str
    safety_notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    markdown_report: str
    disclaimer: str
    engine: Literal["langgraph", "fallback"] = "langgraph"
    agent_trace: list[AgentTraceStep] = Field(default_factory=list)


class StoredReportSummary(BaseModel):
    report_id: str
    created_at: datetime
    filename: str
    abnormal_count: int
    attention_count: int
