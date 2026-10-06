@echo off
REM ============================================
REM  一键启动:模型服务(llama.cpp, 8081)+ 助手 API(8000)
REM  端口与 .env 的 MODEL_URL 对应;模型文件在 E:\Ollama\gguf。
REM  先杀残留 llama-server,否则 CUDA 显存不足起不来(见 start-spark.bat 的坑)。
REM  API 先起也没关系:模型没就绪时请求会拿到友好提示,就绪后自动恢复。
REM ============================================
taskkill /F /IM llama-server.exe >nul 2>&1
start "Spark 模型服务 (8081)" /D E:\Ollama\llamacpp E:\Ollama\llamacpp\llama-server.exe -m E:\Ollama\gguf\Spark-X2.5-4B-Q4_KM.gguf -ngl 99 -c 8192 --host 127.0.0.1 --port 8081
cd /d %~dp0
C:\Users\lenovo\.workbuddy\binaries\python\envs\default\Scripts\python.exe run.py
