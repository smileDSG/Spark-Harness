FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app/evals:/app/evals/research \
    SPARK_PROJECT_DIR=/app

COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/
COPY evals/ ./evals/
COPY connectors/ ./connectors/
COPY experts/ ./experts/
COPY examples/ ./examples/
COPY notes/ ./notes/

RUN pip install --no-cache-dir \
        fastapi uvicorn pydantic requests python-multipart \
    && useradd -m -u 10001 spark \
    && mkdir -p /app/data /app/skills /app/workspace /app/models \
    && chown -R spark:spark /app

USER spark

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
