"""Runs one trading day for the paper-trading bots (PAPER ONLY), with no window.
Started by Windows Task Scheduler via pythonw.exe. Output goes to data/bots/runner.log."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
os.makedirs(os.path.join("data", "bots"), exist_ok=True)
log = open(os.path.join("data", "bots", "runner.log"), "a", buffering=1, encoding="utf-8")
sys.stdout = sys.stderr = log

from backend import bots  # noqa: E402

try:
    bots.main(sys.argv[1:] or ["day"])
except Exception:
    import traceback
    traceback.print_exc()
    raise
