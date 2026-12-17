@echo off
rem Run the orchestrator from this checkout without installing it.
setlocal
set "PYTHONPATH=%~dp0src"
uv run --no-project --python 3.12 python -m research_orchestrator %*
