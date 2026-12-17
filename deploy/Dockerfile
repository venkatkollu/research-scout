FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend RESEARCH_SCOUT_HOME=/data

WORKDIR /app

COPY backend /app/backend
# Build the UI first (`cd frontend && npm run build`); the backend serves frontend/dist.
COPY frontend/dist /app/frontend/dist

RUN pip install --no-cache-dir \
    "fastapi>=0.115" "uvicorn[standard]>=0.32" "httpx>=0.28" "orjson>=3.10" \
    "pycountry>=24.6" "pydantic-settings>=2.6" "pypdf>=7.2.0" "cryptography>=43" \
    "dnspython>=2.7" "psycopg[binary]>=3.2"

RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000
CMD ["python", "-m", "app.autonomy.cli", "serve", "--host", "0.0.0.0", "--port", "8000"]
