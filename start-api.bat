@echo off
REM ============================================
REM  Start the local assistant API (FastAPI)
REM  Docs: http://127.0.0.1:8000/docs
REM  NOTE: the model service (start-spark.bat) must be running first.
REM ============================================
cd /d %~dp0
C:\Users\lenovo\.workbuddy\binaries\python\envs\default\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
