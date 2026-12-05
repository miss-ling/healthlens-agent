from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parent
BOOTSTRAP_FLAG = "HEALTHLENS_BOOTSTRAPPED"


def runtime_works(python_executable: Path) -> bool:
    if not python_executable.exists():
        return False
    check = (
        "import sys; "
        "assert sys.version_info >= (3, 10); "
        "import fastapi, uvicorn, langgraph, langchain_core"
    )
    try:
        result = subprocess.run(
            [str(python_executable), "-c", check],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def runtime_candidates() -> list[Path]:
    candidates = [
        ROOT / ".venv-healthlens" / "bin" / "python",
        ROOT / ".venv" / "bin" / "python",
        Path("/opt/anaconda3/bin/python"),
        Path("/usr/local/bin/python3"),
        Path(shutil.which("python3") or ""),
    ]
    return [candidate for candidate in candidates if str(candidate) and candidate.exists()]


def switch_runtime() -> bool:
    if os.getenv(BOOTSTRAP_FLAG) == "1":
        return False

    current = Path(sys.executable).resolve()
    for candidate in runtime_candidates():
        resolved = candidate.resolve()
        if resolved == current or not runtime_works(resolved):
            continue
        print(f"当前解释器不可用，自动切换到：{resolved}")
        environment = os.environ.copy()
        environment[BOOTSTRAP_FLAG] = "1"
        os.execve(
            str(resolved),
            [str(resolved), str(ROOT / "main.py"), *sys.argv[1:]],
            environment,
        )
    return False


def load_uvicorn():
    if sys.version_info < (3, 10):
        switch_runtime()
        raise SystemExit(
            "HealthLens Agent 需要 Python 3.10 或更高版本。"
            "请选择 .venv-healthlens 中的解释器，或创建 Python 3.10+ 环境。"
        )

    try:
        return importlib.import_module("uvicorn")
    except ModuleNotFoundError:
        switch_runtime()
        raise SystemExit(
            "未找到包含 FastAPI 和 Uvicorn 的 Python 环境。"
            "请在项目目录执行：bash scripts/install_macos.sh"
        )


uvicorn = load_uvicorn()
if os.getenv("HEALTHLENS_CHECK_ONLY") == "1":
    print(f"Python runtime ready: {sys.executable}")
    raise SystemExit(0)

from app.config import get_settings  # noqa: E402


def open_browser(url: str) -> None:
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()


if __name__ == "__main__":
    settings = get_settings()
    url = f"http://{settings.app_host}:{settings.app_port}"
    print(f"HealthLens Agent running at {url}")
    open_browser(url)
    uvicorn.run(
        "app.api:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=False,
    )
