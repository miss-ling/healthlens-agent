from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


class MedicalKnowledgeBase:
    def __init__(self, path: Path):
        self.path = path
        self.items: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))

    def find_metric(self, name: str, text: str = "") -> dict[str, Any] | None:
        haystack = f"{name} {text}".lower()
        for item in self.items:
            if any(alias.lower() in haystack for alias in item["aliases"]):
                return item
        return None

    def get(self, metric_id: str) -> dict[str, Any] | None:
        return next((item for item in self.items if item["id"] == metric_id), None)

    def search(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        query_tokens = self._tokens(query)
        scored: list[tuple[float, dict[str, Any]]] = []
        for item in self.items:
            searchable = " ".join(
                [
                    item["display_name"],
                    " ".join(item["aliases"]),
                    item["summary"],
                    " ".join(item["possible_factors"]),
                ]
            )
            tokens = self._tokens(searchable)
            overlap = len(query_tokens & tokens)
            score = overlap / max(len(query_tokens), 1)
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    @staticmethod
    def _tokens(value: str) -> set[str]:
        lowered = value.lower()
        latin = re.findall(r"[a-z0-9]+", lowered)
        chinese = re.findall(r"[\u4e00-\u9fff]", lowered)
        return set(latin + chinese)

