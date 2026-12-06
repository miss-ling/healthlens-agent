from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


MetricStatus = Literal["low", "normal", "high", "unknown"]
TrendDirection = Literal["up", "down", "stable", "new", "unavailable"]
TraceStatus = Literal["completed", "warning", "fallback"]
ReviewStatus = Literal["not_required", "pending", "approved", "rejected"]
WorkflowStatus = Literal["running", "completed", "failed"]
ReferenceSource = Literal["report", "knowledge_base", "unknown"]


class PatientInfo(BaseModel):
    name: str = "未填写"
    sex: str = "未填写"
    age: int | None = None
    exam_date: str = ""


class PatientLoginRequest(BaseModel):
    phone: str = Field(pattern=r"^1[3-9]\d{9}$")
    name: str = Field(min_length=2, max_length=50)

    @field_validator("phone", mode="before")
    @classmethod
    def normalize_phone(cls, value):
        return "".join(character for character in str(value) if character.isdigit())

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 2:
            raise ValueError("姓名至少需要 2 个字符")
        return normalized


class PatientAccount(BaseModel):
    patient_id: str
    name: str
    phone_masked: str
    created_at: datetime
    last_login_at: datetime


class PatientLoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    patient: PatientAccount


class MetricObservation(BaseModel):
    metric_id: str
    name: str
    raw_value: str
    numeric_value: float | None = None
    secondary_value: float | None = None
    unit: str = ""
    reference_text: str = ""
    reference_low: float | None = None
    reference_high: float | None = None
    secondary_reference_high: float | None = None
    reference_source: ReferenceSource = "unknown"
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
    actor_id: str = "system"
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
    allow_demo_history: bool = False


class AnalysisResult(BaseModel):
    report_id: str
    owner_id: str = "local-user"
    workflow_id: str = ""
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
    review_status: ReviewStatus = "not_required"
    review_reason: str = ""


class StoredReportSummary(BaseModel):
    report_id: str
    owner_id: str = "local-user"
    workflow_id: str = ""
    created_at: datetime
    filename: str
    abnormal_count: int
    attention_count: int
    review_status: ReviewStatus = "not_required"
    review_reason: str = ""


class ReviewDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=1000)


class WorkflowRunInfo(BaseModel):
    workflow_id: str
    owner_id: str
    status: WorkflowStatus
    started_at: datetime
    completed_at: datetime | None = None
    report_id: str = ""
    error: str = ""
