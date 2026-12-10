"""Starts the StockWatcher app at http://localhost:8000 with no window.
Run with pythonw.exe (Windows Task Scheduler does this at log-on). Output goes to data/server.log."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
sys.path.insert(0, ROOT)
os.makedirs("data", exist_ok=True)
log = open(os.path.join("data", "server.log"), "a", buffering=1, encoding="utf-8")
sys.stdout = sys.stderr = log

import uvicorn  # noqa: E402

uvicorn.run("backend.app:app", host="127.0.0.1", port=8000, use_colors=False)
