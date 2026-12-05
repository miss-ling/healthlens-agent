from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import SUPPORTED_REPORT_EXTENSIONS, get_settings
from app.models import AnalysisResult, AnalyzeTextRequest, StoredReportSummary
from app.pipeline import pipeline


settings = get_settings()
app = FastAPI(
    title=settings.app_name,
    description="Multimodal medical checkup report analysis agent",
    version=settings.app_version,
)
app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")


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


@app.post("/api/analyze/text", response_model=AnalysisResult)
def analyze_text(request: AnalyzeTextRequest):
    return pipeline.analyze_text(
        text=request.text,
        filename=request.filename,
        use_history=request.use_history,
    )


@app.post("/api/analyze/upload", response_model=AnalysisResult)
async def analyze_upload(file: UploadFile = File(...)):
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
    return await pipeline.analyze_upload(file)


@app.get("/api/reports", response_model=list[StoredReportSummary])
def list_reports():
    return pipeline.repository.list_reports()


@app.get("/api/reports/{report_id}", response_model=AnalysisResult)
def get_report(report_id: str):
    result = pipeline.repository.get(report_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return result


@app.get("/api/reports/{report_id}/markdown")
def download_report(report_id: str):
    result = pipeline.repository.get(report_id)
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
