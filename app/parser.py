from __future__ import annotations

import base64
import csv
import json
import re
from io import StringIO
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from app.config import Settings
from app.knowledge import MedicalKnowledgeBase
from app.models import MetricObservation, PatientInfo


class ReportParser:
    def __init__(self, settings: Settings, knowledge: MedicalKnowledgeBase):
        self.settings = settings
        self.knowledge = knowledge

    async def parse_upload(self, upload: UploadFile) -> tuple[str, list[str]]:
        filename = (upload.filename or "upload").lower()
        content = await upload.read()
        warnings: list[str] = []

        if filename.endswith((".txt", ".md", ".csv")):
            text = content.decode("utf-8-sig", errors="ignore")
            if filename.endswith(".csv"):
                text = self._parse_csv(text, warnings)
            return text, warnings
        if filename.endswith(".json"):
            text = content.decode("utf-8-sig", errors="ignore")
            return self._parse_json(text, warnings), warnings
        if filename.endswith(".pdf"):
            text = self._parse_pdf(content, warnings)
            return text or self.sample_report(), warnings
        if filename.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
            text = self._parse_image(content, filename, warnings)
            return text or self.sample_report(), warnings

        warnings.append("暂不支持该文件格式，已使用示例报告继续演示。")
        return self.sample_report(), warnings

    def sample_report(self) -> str:
        return (self.settings.data_dir / "sample_report.txt").read_text(encoding="utf-8")

    def _parse_pdf(self, content: bytes, warnings: list[str]) -> str:
        try:
            try:
                import pymupdf as fitz  # type: ignore
            except ImportError:
                import fitz  # type: ignore

            document = fitz.open(stream=content, filetype="pdf")
            pages: list[str] = []
            for page_number, page in enumerate(document, start=1):
                page_text = page.get_text().strip()
                if page_text:
                    pages.append(f"【第 {page_number} 页】\n{page_text}")
            if not pages:
                warnings.append("PDF 未检测到可提取文本，可能是扫描件，请上传图片或启用 OCR。")
            return "\n\n".join(pages)
        except Exception as exc:
            warnings.append(f"PDF 文本层解析不可用，已回退到示例报告：{exc}")
            return ""

    def _parse_image(self, content: bytes, filename: str, warnings: list[str]) -> str:
        if self.settings.real_llm_ready:
            text = self._parse_image_with_llm(content, filename, warnings)
            if text:
                return text
        if not self.settings.use_paddle_ocr:
            warnings.append(
                "当前轻量模式未启用图片识别。可配置真实多模态模型，"
                "或在 .env 中设置 USE_PADDLE_OCR=true。"
            )
            return ""
        try:
            from paddleocr import PaddleOCR  # type: ignore

            image_path = self.settings.data_dir / "uploads" / Path(filename).name
            image_path.parent.mkdir(parents=True, exist_ok=True)
            image_path.write_bytes(content)
            engine = PaddleOCR(use_doc_orientation_classify=False, lang="ch")
            result = engine.predict(str(image_path))
            lines: list[str] = []
            for page in result:
                for item in page.get("rec_texts", []):
                    lines.append(str(item))
            return "\n".join(lines)
        except Exception as exc:
            warnings.append(f"PaddleOCR 调用失败，已回退到示例报告：{exc}")
            return ""

    def _parse_image_with_llm(
        self,
        content: bytes,
        filename: str,
        warnings: list[str],
    ) -> str:
        try:
            from openai import OpenAI

            mime_type = _image_mime_type(filename)
            encoded = base64.b64encode(content).decode("ascii")
            client = OpenAI(
                api_key=self.settings.openai_api_key,
                base_url=self.settings.openai_base_url,
            )
            response = client.chat.completions.create(
                model=self.settings.vision_model,
                temperature=0,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "你是体检报告 OCR 助手。请逐行输出图片中的文字，"
                            "保留指标名称、结果、单位、参考范围、患者信息和检查日期。"
                            "不要诊断，不要解释，不要编造图片中不存在的内容。"
                        ),
                    },
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "提取这份体检报告的全部文字。"},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
                            },
                        ],
                    },
                ],
            )
            text = (response.choices[0].message.content or "").strip()
            if text:
                return text
            warnings.append("多模态模型未返回可识别文字，已尝试其他图片解析方式。")
        except Exception as exc:
            warnings.append(f"多模态图片解析失败，已尝试其他图片解析方式：{exc}")
        return ""

    def _parse_json(self, text: str, warnings: list[str]) -> str:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            warnings.append(f"JSON 格式无效，已按普通文本解析：{exc.msg}")
            return text
        return _structured_payload_to_text(payload, self.knowledge, warnings)

    def _parse_csv(self, text: str, warnings: list[str]) -> str:
        rows = list(csv.DictReader(StringIO(text)))
        if not rows:
            warnings.append("CSV 未包含可读取的数据行，已按普通文本解析。")
            return text
        normalized_rows = [
            {str(key).strip(): str(value).strip() for key, value in row.items() if key}
            for row in rows
        ]
        return _structured_payload_to_text(
            {"metrics": normalized_rows},
            self.knowledge,
            warnings,
        )


def parse_patient_info(text: str) -> PatientInfo:
    def find(pattern: str) -> str | None:
        match = re.search(pattern, text)
        return match.group(1).strip() if match else None

    age_text = find(r"年龄\s*[:：]\s*(\d+)")
    return PatientInfo(
        name=find(r"姓名\s*[:：]\s*([^\n]+)") or "未填写",
        sex=find(r"性别\s*[:：]\s*([^\n]+)") or "未填写",
        age=int(age_text) if age_text else None,
        exam_date=find(r"(?:检查日期|体检日期)\s*[:：]\s*([^\n]+)") or "",
    )


def parse_metrics(text: str, knowledge: MedicalKnowledgeBase) -> list[MetricObservation]:
    metrics: list[MetricObservation] = []
    for line in text.splitlines():
        metric: MetricObservation | None = None
        if (":" in line or "：" in line) and any(
            marker in line for marker in ("参考范围", "参考区间", "参考值")
        ):
            metric = _parse_colon_line(line, knowledge)
        elif "|" in line:
            metric = _parse_table_line(line, knowledge)
        if metric is not None:
            metrics.append(metric)
    return _deduplicate(metrics)


def _parse_colon_line(
    line: str,
    knowledge: MedicalKnowledgeBase,
) -> MetricObservation | None:
    name, remainder = re.split(r"[:：]", line, maxsplit=1)
    name = name.strip()
    item = knowledge.find_metric(name, remainder)
    if item is None:
        return None

    value_match = re.search(r"(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)", remainder)
    if not value_match:
        return None
    raw_value = value_match.group(1)
    reported_reference = _extract_reported_reference_text(remainder)
    return _build_metric(
        item=item,
        name=name,
        raw_value=raw_value,
        remainder=remainder,
        reference_text=reported_reference or item.get("reference_text", ""),
        reference_from_report=reported_reference is not None,
        unit=_extract_unit(remainder, item),
    )


def _parse_table_line(
    line: str,
    knowledge: MedicalKnowledgeBase,
) -> MetricObservation | None:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    if len(cells) < 2 or all(set(cell) <= {"-", ":", " "} for cell in cells):
        return None
    item = knowledge.find_metric(cells[0])
    if item is None:
        return None

    value_cell = next(
        (cell for cell in cells[1:] if re.search(r"\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?", cell)),
        "",
    )
    value_match = re.search(r"(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)", value_cell)
    if not value_match:
        return None
    reported_reference = next(
        (cell for cell in cells[1:] if re.search(r"\d\s*[-~至]\s*\d", cell)),
        None,
    )
    reference_text = reported_reference or item.get("reference_text", "")
    remainder = " ".join(cells[1:])
    return _build_metric(
        item=item,
        name=cells[0],
        raw_value=value_match.group(1),
        remainder=remainder,
        reference_text=reference_text,
        reference_from_report=reported_reference is not None,
        unit=_extract_unit(value_cell, item),
    )


def _build_metric(
    item: dict[str, Any],
    name: str,
    raw_value: str,
    remainder: str,
    reference_text: str,
    reference_from_report: bool,
    unit: str,
) -> MetricObservation:
    numeric_value = _primary_number(raw_value)
    secondary_value = _secondary_number(raw_value)
    reference_low = item.get("normal_low")
    reference_high = item.get("normal_high")
    secondary_reference_high = item.get("secondary_normal_high")
    reference_source = "knowledge_base"
    if reference_from_report:
        reported_bounds = _parse_reference_bounds(reference_text)
        if reported_bounds[0] is not None or reported_bounds[1] is not None:
            (
                reference_low,
                reference_high,
                secondary_reference_high,
            ) = reported_bounds
            reference_source = "report"
    status, severity = classify_metric(
        numeric_value,
        item,
        secondary_value=secondary_value,
        reference_low=reference_low,
        reference_high=reference_high,
        secondary_reference_high=secondary_reference_high,
    )
    return MetricObservation(
        metric_id=item["id"],
        name=name,
        raw_value=raw_value,
        numeric_value=numeric_value,
        secondary_value=secondary_value,
        unit=unit,
        reference_text=reference_text,
        reference_low=(
            float(reference_low) if reference_low is not None else None
        ),
        reference_high=(
            float(reference_high) if reference_high is not None else None
        ),
        secondary_reference_high=(
            float(secondary_reference_high)
            if secondary_reference_high is not None
            else None
        ),
        reference_source=reference_source,
        status=status,
        severity=severity,
    )


def _structured_payload_to_text(
    payload: Any,
    knowledge: MedicalKnowledgeBase,
    warnings: list[str],
) -> str:
    if isinstance(payload, list):
        patient: dict[str, Any] = {}
        metrics_payload = payload
    elif isinstance(payload, dict):
        patient = payload.get("patient", payload.get("patient_info", {}))
        metrics_payload = payload.get("metrics", payload.get("items", []))
    else:
        warnings.append("JSON 顶层需为对象或数组，已按普通文本解析。")
        return json.dumps(payload, ensure_ascii=False)

    if not isinstance(patient, dict):
        patient = {}
    if not isinstance(metrics_payload, list):
        warnings.append("JSON 中的 metrics 字段需为数组，已按普通文本解析。")
        return json.dumps(payload, ensure_ascii=False)

    lines = ["【基本信息】"]
    patient_fields = {
        "name": ("姓名", patient.get("name")),
        "sex": ("性别", patient.get("sex", patient.get("gender"))),
        "age": ("年龄", patient.get("age")),
        "exam_date": ("检查日期", patient.get("exam_date", patient.get("date"))),
    }
    for _, (label, value) in patient_fields.items():
        if value not in (None, ""):
            lines.append(f"{label}: {value}")

    lines.extend(["", "【检验指标】"])
    converted = 0
    for index, raw_item in enumerate(metrics_payload, start=1):
        if not isinstance(raw_item, dict):
            warnings.append(f"第 {index} 条指标不是对象，已跳过。")
            continue
        name = str(
            raw_item.get("name")
            or raw_item.get("metric")
            or raw_item.get("item")
            or ""
        ).strip()
        item = knowledge.find_metric(name, json.dumps(raw_item, ensure_ascii=False))
        if item is None:
            warnings.append(f"未能识别结构化指标：{name or f'第 {index} 条'}，已跳过。")
            continue
        value = raw_item.get("value", raw_item.get("result"))
        if value in (None, ""):
            warnings.append(f"指标 {name} 缺少 value/result 字段，已跳过。")
            continue
        unit = str(raw_item.get("unit") or item.get("unit", "")).strip()
        reference = str(
            raw_item.get("reference")
            or raw_item.get("reference_range")
            or raw_item.get("ref_range")
            or item.get("reference_text", "")
        ).strip()
        lines.append(f"{name}: {value} {unit} 参考范围 {reference}")
        converted += 1

    if converted == 0:
        warnings.append("结构化文件中未找到可识别的体检指标。")
    return "\n".join(lines)


def _image_mime_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return {
        ".png": "image/png",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }.get(suffix, "image/jpeg")


def classify_metric(
    value: float | None,
    item: dict[str, Any],
    secondary_value: float | None = None,
    reference_low: float | None = None,
    reference_high: float | None = None,
    secondary_reference_high: float | None = None,
) -> tuple[str, str]:
    if value is None:
        return "unknown", "unknown"
    low = reference_low if reference_low is not None else item.get("normal_low")
    high = reference_high if reference_high is not None else item.get("normal_high")
    secondary_high = (
        secondary_reference_high
        if secondary_reference_high is not None
        else item.get("secondary_normal_high")
    )
    if low is not None and value < float(low):
        distance = (float(low) - value) / max(float(low), 0.1)
        return "low", "attention" if distance >= 0.15 else "watch"
    if high is not None and value > float(high):
        distance = (value - float(high)) / max(float(high), 0.1)
        return "high", "attention" if distance >= 0.15 else "watch"
    if (
        secondary_value is not None
        and secondary_high is not None
        and secondary_value > float(secondary_high)
    ):
        distance = (secondary_value - float(secondary_high)) / max(float(secondary_high), 0.1)
        return "high", "attention" if distance >= 0.15 else "watch"
    return "normal", "normal"


def _primary_number(raw_value: str) -> float | None:
    match = re.search(r"\d+(?:\.\d+)?", raw_value)
    return float(match.group(0)) if match else None


def _secondary_number(raw_value: str) -> float | None:
    match = re.search(r"\d+(?:\.\d+)?\s*/\s*(\d+(?:\.\d+)?)", raw_value)
    return float(match.group(1)) if match else None


def _extract_reported_reference_text(remainder: str) -> str | None:
    match = re.search(r"(?:参考范围|参考区间|参考值)\s*[:：]?\s*([^\n]+)", remainder)
    return match.group(1).strip() if match else None


def _parse_reference_bounds(
    reference_text: str,
) -> tuple[float | None, float | None, float | None]:
    normalized = reference_text.replace("–", "-").replace("—", "-")
    range_match = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:-|~|至)\s*(\d+(?:\.\d+)?)"
        r"(?:\s*/\s*(\d+(?:\.\d+)?))?",
        normalized,
    )
    if range_match:
        return (
            float(range_match.group(1)),
            float(range_match.group(2)),
            float(range_match.group(3)) if range_match.group(3) else None,
        )
    upper_match = re.search(
        r"(?:低于|不高于|小于|最高)\s*(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?",
        normalized,
    )
    if upper_match:
        return (
            None,
            float(upper_match.group(1)),
            float(upper_match.group(2)) if upper_match.group(2) else None,
        )
    lower_match = re.search(r"(?:高于|不低于|大于)\s*(\d+(?:\.\d+)?)", normalized)
    if lower_match:
        return float(lower_match.group(1)), None, None
    return None, None, None


def _extract_unit(remainder: str, item: dict[str, Any]) -> str:
    before_reference = re.split(r"参考范围|参考区间|参考值", remainder, maxsplit=1)[0]
    units = [
        "10^9/L",
        "10^12/L",
        "mmol/L",
        "umol/L",
        "μmol/L",
        "U/L",
        "g/L",
        "mg/dL",
        "mmHg",
        "kg/m2",
        "%",
    ]
    for unit in units:
        if unit in before_reference:
            return unit
    return item.get("unit", "")


def _deduplicate(metrics: list[MetricObservation]) -> list[MetricObservation]:
    seen: dict[str, MetricObservation] = {}
    for metric in metrics:
        existing = seen.get(metric.metric_id)
        if existing is None:
            seen[metric.metric_id] = metric
        elif metric.metric_id == "blood_pressure" and len(metric.raw_value) > len(
            existing.raw_value
        ):
            seen[metric.metric_id] = metric
    return list(seen.values())
