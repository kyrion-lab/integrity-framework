"""Run core/memory/memory_lint.py as a subprocess, like a user would."""
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "core" / "memory" / "memory_lint.py"


def run(*args):
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True, timeout=30)
