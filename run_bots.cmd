@echo off
rem Runs one trading day for the paper-trading bots (PAPER ONLY). Started by Windows Task Scheduler.
cd /d "%~dp0"
if not exist data\bots mkdir data\bots
set PYTHONIOENCODING=utf-8
.venv\Scripts\python.exe -m backend.bots day >> data\bots\runner.log 2>&1
