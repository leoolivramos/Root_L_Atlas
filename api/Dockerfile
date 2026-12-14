FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir \
    fastapi "uvicorn[standard]" asyncpg "sqlalchemy[asyncio]" \
    alembic psycopg2-binary pydantic pydantic-settings pyyaml \
    python-dotenv loguru orjson shapely pyproj openai \
    pytest pytest-asyncio httpx pytest-cov

COPY . .

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --host ${API_HOST:-0.0.0.0} --port ${API_PORT:-8000} --workers 2"]
