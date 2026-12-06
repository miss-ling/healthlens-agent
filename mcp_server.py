from __future__ import annotations

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    try:
        from mcp.server.mcpserver import MCPServer as FastMCP
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(
            "缺少 mcp 依赖，请先执行：pip install -r requirements-optional.txt"
        ) from exc

from app.config import get_settings
from app.knowledge import MedicalKnowledgeBase
from app.pipeline import pipeline
from app.storage import ReportRepository


settings = get_settings()
knowledge = MedicalKnowledgeBase(settings.data_dir / "medical_knowledge.json")
repository = ReportRepository(
    settings.database_path,
    encryption_secret=settings.data_encryption_key or settings.patient_identity_secret,
)
mcp = FastMCP("HealthLens Medical Tools")


@mcp.tool()
def get_reference_range(metric_name: str) -> dict:
    """Return the reference range stored for a medical metric."""
    item = knowledge.find_metric(metric_name)
    if item is None:
        return {"found": False, "message": "未找到该指标"}
    return {
        "found": True,
        "metric_id": item["id"],
        "display_name": item["display_name"],
        "unit": item["unit"],
        "reference_text": item["reference_text"],
    }


@mcp.tool()
def search_medical_knowledge(query: str, limit: int = 3) -> list[dict]:
    """Search local medical knowledge for explanations and sources."""
    return [
        {
            "id": item["id"],
            "name": item["display_name"],
            "summary": item["summary"],
            "follow_up": item["follow_up"],
            "sources": item["sources"],
        }
        for item in knowledge.search(query, limit=limit)
    ]


@mcp.tool()
def list_saved_reports(owner_id: str = "local-user", limit: int = 20) -> list[dict]:
    """List recent HealthLens reports saved in the local SQLite database."""
    return [
        item.model_dump(mode="json")
        for item in repository.list_reports(owner_id)[: max(1, min(limit, 50))]
    ]


@mcp.tool()
def get_saved_report(report_id: str, owner_id: str = "local-user") -> dict:
    """Return a saved report by its report ID."""
    result = repository.get(report_id, owner_id=owner_id)
    if result is None:
        return {"found": False, "message": "报告不存在"}
    return {"found": True, "report": result.model_dump(mode="json")}


@mcp.tool()
def get_metric_catalog() -> list[dict]:
    """Return all medical metrics supported by the local knowledge base."""
    return pipeline.toolbox.metric_catalog()


@mcp.tool()
def analyze_checkup_report(
    text: str,
    owner_id: str = "local-user",
    filename: str = "mcp-report.txt",
    allow_demo_history: bool = False,
) -> dict:
    """Run the multi-agent pipeline and persist a structured analysis."""
    result = pipeline.analyze_text(
        text=text,
        filename=filename,
        use_history=True,
        allow_demo_history=allow_demo_history,
        owner_id=owner_id,
    )
    return result.model_dump(mode="json")


@mcp.tool()
def export_report_markdown(report_id: str, owner_id: str = "local-user") -> dict:
    """Return a saved report as Markdown for downstream export."""
    result = repository.get(report_id, owner_id=owner_id)
    if result is None:
        return {"found": False, "message": "报告不存在"}
    return {
        "found": True,
        "report_id": report_id,
        "filename": f"healthlens-{report_id}.md",
        "markdown": result.markdown_report,
    }


if __name__ == "__main__":
    mcp.run()
