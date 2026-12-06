from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.pipeline import HealthLensPipeline  # noqa: E402
from app.storage import ReportRepository  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run repeated HealthLens smoke tests.")
    parser.add_argument("--runs", type=int, default=100)
    args = parser.parse_args()

    success_count = 0
    durations: list[float] = []
    first_result = None
    with TemporaryDirectory() as directory:
        settings = Settings(
            database_path=Path(directory) / "verification.db",
            checkpoint_path=Path(directory) / "checkpoints.db",
        )
        pipeline = HealthLensPipeline(
            settings=settings,
            repository=ReportRepository(settings.database_path),
        )
        report_text = (settings.data_dir / "sample_report.txt").read_text(encoding="utf-8")
        for index in range(max(1, args.runs)):
            started = time.perf_counter()
            try:
                result = pipeline.analyze_text(
                    report_text,
                    filename=f"verification-{index + 1}.txt",
                    owner_id="verification-user",
                )
                success = (
                    result.engine == "langgraph"
                    and len(result.metrics) == 12
                    and result.abnormal_count == 6
                    and result.attention_count == 1
                    and len(result.agent_trace) == 6
                )
                if success:
                    success_count += 1
                    first_result = first_result or result
            except Exception:
                success = False
            durations.append((time.perf_counter() - started) * 1000)
        pipeline.close()

    summary = {
        "runs": max(1, args.runs),
        "success": success_count,
        "success_rate": round(success_count / max(1, args.runs), 4),
        "metrics": len(first_result.metrics) if first_result else 0,
        "abnormal_count": first_result.abnormal_count if first_result else 0,
        "attention_count": first_result.attention_count if first_result else 0,
        "mean_latency_ms": round(statistics.mean(durations), 2),
        "p95_latency_ms": round(sorted(durations)[int(len(durations) * 0.95) - 1], 2),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if success_count == max(1, args.runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
