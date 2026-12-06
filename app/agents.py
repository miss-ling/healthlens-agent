from __future__ import annotations

from collections.abc import Iterable
from time import perf_counter

from app.knowledge import MedicalKnowledgeBase
from app.models import (
    AgentTraceStep,
    AnalysisResult,
    MetricObservation,
    PatientInfo,
    ToolCallRecord,
)
from app.parser import parse_metrics, parse_patient_info
from app.storage import ReportRepository
from app.tools import MedicalToolbox


class ExtractionAgent:
    """Extracts patient metadata and normalized metrics from report text."""

    def __init__(self, knowledge: MedicalKnowledgeBase):
        self.knowledge = knowledge

    def run(
        self,
        text: str,
        warnings: list[str],
    ) -> tuple[PatientInfo, list[MetricObservation], AgentTraceStep]:
        started = perf_counter()
        patient = parse_patient_info(text)
        metrics = parse_metrics(text, self.knowledge)
        if not metrics:
            warnings.append("未从文本中识别到带参考范围的结构化指标，请检查报告格式。")
        status = "completed" if metrics else "warning"
        trace = AgentTraceStep(
            agent="ExtractionAgent",
            action="解析患者信息与检验指标",
            status=status,
            detail=f"识别患者信息并提取 {len(metrics)} 项结构化指标",
            duration_ms=_elapsed_ms(started),
        )
        return patient, metrics, trace


class KnowledgeAgent:
    """Attaches local medical knowledge to extracted metrics."""

    def __init__(self, toolbox: MedicalToolbox):
        self.toolbox = toolbox

    def run(
        self,
        metrics: Iterable[MetricObservation],
    ) -> tuple[list[MetricObservation], AgentTraceStep]:
        started = perf_counter()
        enriched: list[MetricObservation] = []
        tool_calls: list[ToolCallRecord] = []
        for metric in metrics:
            response = self.toolbox.call("get_reference_range", metric_name=metric.name)
            tool_calls.append(response.record)
            item = response.data
            if item:
                metric.explanation = item["summary"]
                metric.possible_factors = list(item["possible_factors"])
                metric.follow_up = item["follow_up"]
                metric.sources = list(item["sources"])
            else:
                fallback = self.toolbox.call(
                    "search_medical_knowledge",
                    query=metric.name,
                    limit=1,
                )
                tool_calls.append(fallback.record)
                if fallback.data:
                    matched = fallback.data[0]
                    metric.explanation = matched["summary"]
                    metric.possible_factors = list(matched["possible_factors"])
                    metric.follow_up = matched["follow_up"]
                    metric.sources = list(matched["sources"])
            enriched.append(metric)

        matched_count = sum(bool(metric.explanation) for metric in enriched)
        trace = AgentTraceStep(
            agent="KnowledgeAgent",
            action="查询参考区间并注入医学知识",
            status="completed" if matched_count == len(enriched) else "warning",
            detail=f"为 {matched_count}/{len(enriched)} 项指标补充了解释与复查建议",
            duration_ms=_elapsed_ms(started),
            tool_calls=tool_calls,
        )
        return enriched, trace


class TrendAnalysisAgent:
    """Compares the current report with the latest known report."""

    def run(
        self,
        metrics: list[MetricObservation],
        previous_metrics: dict[str, MetricObservation],
    ) -> tuple[list[MetricObservation], AgentTraceStep]:
        started = perf_counter()
        compared_count = 0
        for metric in metrics:
            previous = previous_metrics.get(metric.metric_id) or previous_metrics.get(metric.name)
            if previous is None or metric.numeric_value is None or previous.numeric_value is None:
                metric.trend = "new"
                continue

            compared_count += 1
            metric.previous_value = previous.numeric_value
            metric.change_percent = _change_percent(
                metric.numeric_value,
                previous.numeric_value,
            )
            metric.trend = _trend_direction(
                metric.numeric_value,
                previous.numeric_value,
                threshold_ratio=0.03,
            )

            if metric.secondary_value is not None and previous.secondary_value is not None:
                metric.secondary_previous_value = previous.secondary_value
                metric.secondary_change_percent = _change_percent(
                    metric.secondary_value,
                    previous.secondary_value,
                )
                secondary_trend = _trend_direction(
                    metric.secondary_value,
                    previous.secondary_value,
                    threshold_ratio=0.03,
                )
                metric.trend = _merge_trends(metric.trend, secondary_trend)

        trace = AgentTraceStep(
            agent="TrendAnalysisAgent",
            action="读取历史指标并计算变化趋势",
            status="completed",
            detail=f"完成 {compared_count}/{len(metrics)} 项指标的历史趋势对比",
            duration_ms=_elapsed_ms(started),
            tool_calls=[
                ToolCallRecord(
                    tool_name="get_previous_metrics",
                    status="success" if previous_metrics else "skipped",
                    observation=(
                        f"读取 {len(previous_metrics)} 项历史指标"
                        if previous_metrics
                        else "暂无历史指标"
                    ),
                )
            ],
        )
        return metrics, trace


class SafetyAgent:
    """Removes diagnostic phrasing and adds deterministic safety notes."""

    UNSAFE_REPLACEMENTS = {
        "确诊": "提示需要进一步检查",
        "诊断为": "需要结合临床信息评估",
        "患有": "可能存在相关风险，需要由医生判断",
        "服用": "相关处理应遵医嘱，不自行使用",
    }

    def sanitize(self, text: str) -> tuple[str, list[str]]:
        notes: list[str] = []
        sanitized = text
        for unsafe, replacement in self.UNSAFE_REPLACEMENTS.items():
            if unsafe in sanitized:
                notes.append(f"已拦截可能构成诊断或处方建议的表述：{unsafe}")
                sanitized = sanitized.replace(unsafe, replacement)
        return sanitized, notes


class ReportWriterAgent:
    def run(
        self,
        patient: PatientInfo,
        metrics: list[MetricObservation],
        warnings: list[str],
    ) -> tuple[str, str, list[str]]:
        abnormal = [metric for metric in metrics if metric.status != "normal"]
        attention = [metric for metric in metrics if metric.severity == "attention"]
        normal_count = len(metrics) - len(abnormal)

        summary = (
            f"本次共识别 {len(metrics)} 项指标，其中 {normal_count} 项在报告参考区间内，"
            f"{len(abnormal)} 项需要关注。"
        )
        if attention:
            names = "、".join(metric.name for metric in attention[:4])
            summary += f" 建议优先关注：{names}。"
        if any(metric.trend in {"up", "down"} for metric in metrics):
            summary += " 与最近一次记录相比，部分指标存在变化，请结合多次结果综合判断。"

        lines = [
            "# HealthLens 体检报告解读",
            "",
            "## 基本信息",
            f"- 姓名：{patient.name}",
            f"- 性别：{patient.sex}",
            f"- 年龄：{patient.age if patient.age is not None else '未填写'}",
            f"- 检查日期：{patient.exam_date or '未填写'}",
            "",
            "## 结果概览",
            summary,
            "",
            "## 指标明细",
            "| 指标 | 结果 | 参考范围 | 状态 | 趋势 |",
            "| --- | ---: | --- | --- | --- |",
        ]

        status_text = {"low": "偏低", "normal": "正常", "high": "偏高", "unknown": "待确认"}
        trend_text = {
            "up": "上升",
            "down": "下降",
            "stable": "稳定",
            "new": "暂无历史",
            "unavailable": "暂无历史",
        }
        for metric in metrics:
            lines.append(
                f"| {metric.name} | {metric.raw_value} {metric.unit} | "
                f"{metric.reference_text} | {status_text[metric.status]} | "
                f"{trend_text[metric.trend]} |"
            )

        lines.extend(["", "## 重点说明"])
        important = sorted(
            abnormal,
            key=lambda metric: 0 if metric.severity == "attention" else 1,
        )
        if not important:
            lines.append("本次识别到的指标均处于报告给出的参考区间内，仍需结合完整报告和医生意见理解。")
        for metric in important:
            trend_sentence = ""
            if metric.previous_value is not None:
                trend_sentence = (
                    f" 最近一次记录为 {metric.previous_value:g} {metric.unit}，"
                    f"本次变化 {metric.change_percent:+.1f}%。"
                    if metric.change_percent is not None
                    else f" 最近一次记录为 {metric.previous_value:g} {metric.unit}。"
                )
            lines.extend(
                [
                    f"### {metric.name}",
                    f"{metric.explanation}{trend_sentence}",
                    f"- 可能影响因素：{'、'.join(metric.possible_factors) or '需结合个体情况判断'}",
                    f"- 建议：{metric.follow_up}",
                    f"- 来源：{'；'.join(metric.sources) or '报告参考区间'}",
                    "",
                ]
            )

        if warnings:
            lines.extend(["## 解析提醒", *[f"- {warning}" for warning in warnings], ""])

        disclaimer = (
            "本报告仅用于帮助理解体检报告和整理健康信息，不构成疾病诊断、治疗建议或处方。"
            "如有持续异常、明显不适或指标快速变化，请携带原始报告咨询医生。"
        )
        safety_notes = [disclaimer]
        lines.extend(["## 重要提示", disclaimer])
        return summary, "\n".join(lines), safety_notes


class PersistenceAgent:
    """Builds the final API result, saves it, and records the output step."""

    def __init__(self, repository: ReportRepository):
        self.repository = repository

    def run(
        self,
        *,
        patient: PatientInfo,
        metrics: list[MetricObservation],
        summary: str,
        markdown: str,
        safety_notes: list[str],
        warnings: list[str],
        filename: str,
        engine: str,
        owner_id: str,
        workflow_id: str,
        prior_trace: list[AgentTraceStep],
    ) -> tuple[AnalysisResult, AgentTraceStep]:
        started = perf_counter()
        result_id = self.repository.create_report_id()
        abnormal_count = sum(metric.status != "normal" for metric in metrics)
        attention_count = sum(metric.severity == "attention" for metric in metrics)
        review_metrics = [
            metric.name for metric in metrics if metric.severity == "attention"
        ]
        review_status = "pending" if review_metrics else "not_required"
        review_reason = (
            f"重点指标需要人工复核：{'、'.join(review_metrics)}"
            if review_metrics
            else ""
        )
        trace = AgentTraceStep(
            agent="PersistenceAgent",
            action="组装最终结果并保存报告",
            status="completed",
            detail="AnalysisResult 已生成并写入 SQLite，可通过 Web API 或 MCP 查询",
            duration_ms=_elapsed_ms(started),
        )
        result = AnalysisResult(
            report_id=result_id,
            owner_id=owner_id,
            workflow_id=workflow_id,
            patient=patient,
            metrics=metrics,
            abnormal_count=abnormal_count,
            attention_count=attention_count,
            overall_summary=summary or "未能生成报告概览。",
            safety_notes=safety_notes,
            warnings=warnings,
            markdown_report=markdown,
            disclaimer=(
                safety_notes[0]
                if safety_notes
                else "本报告仅用于健康教育，不构成疾病诊断、治疗建议或处方。"
            ),
            engine="langgraph" if engine == "langgraph" else "fallback",
            agent_trace=[*prior_trace, trace],
            review_status=review_status,
            review_reason=review_reason,
        )
        self.repository.save(result, filename)
        return result, trace


def _elapsed_ms(started: float) -> int:
    return max(0, round((perf_counter() - started) * 1000))


def _change_percent(current: float, previous: float) -> float | None:
    if previous == 0:
        return None
    return round((current - previous) / abs(previous) * 100, 1)


def _trend_direction(
    current: float,
    previous: float,
    threshold_ratio: float,
) -> str:
    difference = current - previous
    threshold = max(abs(previous) * threshold_ratio, 0.01)
    if difference > threshold:
        return "up"
    if difference < -threshold:
        return "down"
    return "stable"


def _merge_trends(first: str, second: str) -> str:
    if "up" in {first, second}:
        return "up"
    if "down" in {first, second}:
        return "down"
    return "stable"
