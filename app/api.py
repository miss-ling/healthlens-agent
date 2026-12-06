from __future__ import annotations

import hmac
import re
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import (
    Cookie,
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.auth import AuthenticationError, PatientAuthService
from app.config import SUPPORTED_REPORT_EXTENSIONS, get_settings
from app.models import (
    AnalysisResult,
    AnalyzeTextRequest,
    PatientAccount,
    PatientLoginRequest,
    PatientLoginResponse,
    ReviewDecisionRequest,
    StoredReportSummary,
    WorkflowRunInfo,
)
from app.pipeline import pipeline


settings = get_settings()
auth_service = PatientAuthService(
    repository=pipeline.repository,
    identity_secret=settings.patient_identity_secret,
    session_ttl_hours=settings.session_ttl_hours,
)
app = FastAPI(
    title=settings.app_name,
    description="Multimodal medical checkup report analysis agent",
    version=settings.app_version,
)
app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")

USER_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@app.middleware("http")
async def add_security_headers(request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        return ""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return token.strip()


def request_patient(
    authorization: Annotated[str | None, Header()] = None,
    healthlens_session: Annotated[str | None, Cookie()] = None,
) -> PatientAccount:
    token = extract_bearer_token(authorization) or (healthlens_session or "")
    try:
        return auth_service.authenticate(token)
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.message,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def request_identity(
    patient: Annotated[PatientAccount, Depends(request_patient)],
) -> str:
    return patient.patient_id


def reviewer_identity(
    x_reviewer_id: Annotated[str | None, Header(alias="X-Reviewer-ID")] = None,
    x_reviewer_token: Annotated[str | None, Header(alias="X-Reviewer-Token")] = None,
) -> str:
    reviewer_id = (x_reviewer_id or "").strip()
    if not USER_ID_PATTERN.fullmatch(reviewer_id):
        raise HTTPException(status_code=401, detail="缺少有效的审核人身份")
    if settings.reviewer_token and (
        not x_reviewer_token
        or not hmac.compare_digest(x_reviewer_token, settings.reviewer_token)
    ):
        raise HTTPException(status_code=403, detail="审核令牌无效")
    return reviewer_id


@app.get("/")
def index():
    return FileResponse(settings.static_dir / "index.html")


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.app_version,
        "real_llm": settings.real_llm_ready,
        "paddle_ocr": settings.use_paddle_ocr,
        "milvus": settings.use_milvus,
        "orchestration": "langgraph" if pipeline.graph_enabled else "fallback",
        "workflow_checkpoints": pipeline.checkpointer is not None,
        "storage_backend": "postgresql" if settings.postgres_enabled else "sqlite",
        "patient_login_required": True,
        "reviewer_token_required": bool(settings.reviewer_token),
        "agents": [
            "ExtractionAgent",
            "KnowledgeAgent",
            "TrendAnalysisAgent",
            "ReportWriterAgent",
            "SafetyAgent",
            "PersistenceAgent",
        ],
        "tools": pipeline.toolbox.names,
    }


@app.get("/api/sample")
def sample_report():
    return {"text": pipeline.parser.sample_report()}


@app.post("/api/auth/login", response_model=PatientLoginResponse)
def login(request: PatientLoginRequest, response: Response):
    try:
        result = auth_service.login(request.phone, request.name)
        response.set_cookie(
            key="healthlens_session",
            value=result.access_token,
            max_age=settings.session_ttl_hours * 3600,
            httponly=True,
            secure=settings.session_cookie_secure,
            samesite="strict",
            path="/",
        )
        return result
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.message,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


@app.get("/api/auth/me", response_model=PatientAccount)
def current_patient(
    patient: Annotated[PatientAccount, Depends(request_patient)],
):
    return patient


@app.post("/api/auth/logout")
def logout(
    response: Response,
    authorization: Annotated[str | None, Header()] = None,
    healthlens_session: Annotated[str | None, Cookie()] = None,
):
    auth_service.logout(
        extract_bearer_token(authorization) or (healthlens_session or "")
    )
    response.delete_cookie(
        key="healthlens_session",
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="strict",
    )
    return {"status": "logged_out"}


@app.post("/api/analyze/text", response_model=AnalysisResult)
def analyze_text(
    request: AnalyzeTextRequest,
    owner_id: Annotated[str, Depends(request_identity)],
):
    return pipeline.analyze_text(
        text=request.text,
        filename=request.filename,
        use_history=request.use_history,
        allow_demo_history=request.allow_demo_history,
        owner_id=owner_id,
    )


@app.post("/api/analyze/upload", response_model=AnalysisResult)
async def analyze_upload(
    owner_id: Annotated[str, Depends(request_identity)],
    file: UploadFile = File(...),
    allow_demo_history: bool = Query(default=False),
):
    filename = file.filename or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_REPORT_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"不支持的文件格式：{suffix or '未知'}",
        )
    content = await file.read(settings.max_upload_bytes + 1)
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"文件不能超过 {settings.max_upload_bytes // (1024 * 1024)} MB",
        )
    await file.seek(0)
    return await pipeline.analyze_upload(
        file,
        owner_id=owner_id,
        allow_demo_history=allow_demo_history,
    )


@app.get("/api/reports", response_model=list[StoredReportSummary])
def list_reports(owner_id: Annotated[str, Depends(request_identity)]):
    return pipeline.repository.list_reports(owner_id)


@app.get("/api/reports/{report_id}", response_model=AnalysisResult)
def get_report(
    report_id: str,
    owner_id: Annotated[str, Depends(request_identity)],
):
    result = pipeline.repository.get(report_id, owner_id=owner_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return result


@app.get("/api/reports/{report_id}/markdown")
def download_report(
    report_id: str,
    owner_id: Annotated[str, Depends(request_identity)],
):
    result = pipeline.repository.get(report_id, owner_id=owner_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return Response(
        content=result.markdown_report,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="healthlens-{report_id}.md"'
        },
    )


@app.get("/api/metrics/catalog")
def metric_catalog():
    return pipeline.toolbox.metric_catalog()


@app.get("/api/workflows", response_model=list[WorkflowRunInfo])
def list_workflows(owner_id: Annotated[str, Depends(request_identity)]):
    return pipeline.repository.list_workflows(owner_id)


@app.get("/api/workflows/{workflow_id}")
def get_workflow(
    workflow_id: str,
    owner_id: Annotated[str, Depends(request_identity)],
):
    snapshot = pipeline.get_workflow_snapshot(workflow_id, owner_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return snapshot


@app.get("/api/reviews", response_model=list[StoredReportSummary])
def list_reviews(
    reviewer: Annotated[str, Depends(reviewer_identity)],
    owner_id: str | None = Query(default=None, max_length=64),
):
    del reviewer
    return pipeline.repository.list_reviews(status="pending", owner_id=owner_id)


@app.post("/api/reviews/{report_id}", response_model=AnalysisResult)
def decide_review(
    report_id: str,
    request: ReviewDecisionRequest,
    reviewer: Annotated[str, Depends(reviewer_identity)],
):
    result = pipeline.repository.decide_review(
        report_id=report_id,
        decision=request.decision,
        reviewer=reviewer,
        note=request.note,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return result


@app.get("/api/reviews/{report_id}/audit")
def review_audit(
    report_id: str,
    reviewer: Annotated[str, Depends(reviewer_identity)],
):
    del reviewer
    return pipeline.repository.get_review_audits(report_id)
