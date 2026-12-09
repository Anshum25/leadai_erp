@echo off
cd /d "%~dp0"
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
  .venv\Scripts\crawl4ai-setup
)
start "" http://localhost:8765
.venv\Scripts\python run.py
