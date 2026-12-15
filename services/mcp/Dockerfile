FROM python:3.12-slim

ARG SERVICE
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    SERVICE=${SERVICE}

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY common ./common
COPY mcp_data ./mcp_data
COPY mcp_knowledge ./mcp_knowledge
COPY mcp_actions ./mcp_actions

USER 65534:65534
EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn ${SERVICE}.app:app --host 0.0.0.0 --port 8000"]
