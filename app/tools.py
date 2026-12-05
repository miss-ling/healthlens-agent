from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from langchain_core.tools import StructuredTool

from app.knowledge import MedicalKnowledgeBase
from app.models import MetricObservation, ToolCallRecord
from app.storage import ReportRepository


@dataclass(frozen=True)
class ToolResponse:
    record: ToolCallRecord
    data: Any = None


class MedicalToolbox:
    """Validated local tools shared by all agents and the MCP service."""

    def __init__(
        self,
        knowledge: MedicalKnowledgeBase,
        repository: ReportRepository,
        history_file: Path,
    ):
        self.knowledge = knowledge
        self.repository = repository
        self.history_file = history_file
        self._tools: dict[str, Callable[..., ToolResponse]] = {
            "get_reference_range": self.get_reference_range,
            "search_medical_knowledge": self.search_medical_knowledge,
            "get_previous_metrics": self.get_previous_metrics,
        }
        self.langchain_tools = self._build_langchain_tools()

    @property
    def names(self) -> list[str]:
        return sorted(self._tools)

    def get_reference_range(self, metric_name: str) -> ToolResponse:
        item = self.knowledge.find_metric(metric_name)
        if item is None:
            return ToolResponse(
                ToolCallRecord(
                    tool_name="get_reference_range",
                    status="error",
                    arguments={"metric_name": metric_name},
                    observation="未在本地医学知识库中找到该指标",
                )
            )
        return ToolResponse(
            ToolCallRecord(
                tool_name="get_reference_range",
                arguments={"metric_name": metric_name},
                observation=(
                    f"{item['display_name']}：{item['reference_text']}，"
                    f"参考区间 {item.get('normal_low')}-{item.get('normal_high')} "
                    f"{item.get('unit', '')}"
                ),
            ),
            item,
        )

    def search_medical_knowledge(self, query: str, limit: int = 3) -> ToolResponse:
        safe_limit = max(1, min(int(limit), 10))
        items = self.knowledge.search(query, limit=safe_limit)
        return ToolResponse(
            ToolCallRecord(
                tool_name="search_medical_knowledge",
                arguments={"query": query, "limit": safe_limit},
                status="success" if items else "error",
                observation=f"检索到 {len(items)} 条相关医学知识",
            ),
            items,
        )

    def get_previous_metrics(self) -> ToolResponse:
        metrics = self.repository.get_previous_metrics(self.history_file)
        return ToolResponse(
            ToolCallRecord(
                tool_name="get_previous_metrics",
                status="success" if metrics else "skipped",
                observation=(
                    f"找到 {len(metrics)} 项可用于趋势对比的历史指标"
                    if metrics
                    else "暂无可用于趋势对比的历史指标"
                ),
            ),
            metrics,
        )

    def call(self, name: str, **arguments: Any) -> ToolResponse:
        tool = self._tools.get(name)
        if tool is None:
            return ToolResponse(
                ToolCallRecord(
                    tool_name=name,
                    status="error",
                    arguments=arguments,
                    observation="工具未注册",
                )
            )
        try:
            return tool(**arguments)
        except Exception as exc:
            return ToolResponse(
                ToolCallRecord(
                    tool_name=name,
                    status="error",
                    arguments=arguments,
                    observation=f"工具调用失败：{exc}",
                )
            )

    def metric_catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "id": item["id"],
                "name": item["display_name"],
                "aliases": list(item["aliases"]),
                "unit": item.get("unit", ""),
                "reference_text": item.get("reference_text", ""),
            }
            for item in self.knowledge.items
        ]

    def previous_metric_map(self) -> dict[str, MetricObservation]:
        response = self.get_previous_metrics()
        return response.data or {}

    def _build_langchain_tools(self) -> list[StructuredTool]:
        return [
            StructuredTool.from_function(
                func=self._public_reference_range,
                name="get_reference_range",
                description="查询体检指标的参考区间、单位与医学知识。",
            ),
            StructuredTool.from_function(
                func=self._public_search_knowledge,
                name="search_medical_knowledge",
                description="从本地医学知识库检索指标解释、影响因素和复查建议。",
            ),
            StructuredTool.from_function(
                func=self._public_previous_metrics,
                name="get_previous_metrics",
                description="读取最近一次可用的历史体检指标，用于趋势对比。",
            ),
        ]

    def _public_reference_range(self, metric_name: str) -> dict[str, Any]:
        response = self.get_reference_range(metric_name)
        return response.record.model_dump(mode="json")

    def _public_search_knowledge(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        response = self.search_medical_knowledge(query, limit)
        return [
            {
                "id": item["id"],
                "name": item["display_name"],
                "summary": item["summary"],
                "follow_up": item["follow_up"],
            }
            for item in (response.data or [])
        ]

    def _public_previous_metrics(self) -> dict[str, Any]:
        response = self.get_previous_metrics()
        return {
            "observation": response.record.observation,
            "metrics": {
                name: metric.model_dump(mode="json")
                for name, metric in (response.data or {}).items()
            },
        }
