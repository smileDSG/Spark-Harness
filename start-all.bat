@echo off
REM Start the llama.cpp model service (8081) and Spark API (8000).
REM Keep the title ASCII-only and quote paths for cmd.exe.
taskkill /F /IM llama-server.exe >nul 2>&1
start "Spark Model Server" /D "E:\Ollama\llamacpp" "E:\Ollama\llamacpp\llama-server.exe" -m "E:\Ollama\gguf\Spark-X2.5-4B-Q4_KM.gguf" -ngl 99 -c 8192 --host 127.0.0.1 --port 8081
cd /d "%~dp0"
C:\Users\lenovo\.workbuddy\binaries\python\envs\default\Scripts\python.exe run.py
