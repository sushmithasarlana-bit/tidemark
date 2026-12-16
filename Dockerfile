FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY alembic.ini ./
COPY engine ./engine
# ONE worker only: the scheduler lives inside this process. Two workers would run every job twice.
# Migrations and seeding run at boot when RUN_MIGRATIONS_ON_BOOT=true (idempotent).
CMD ["sh", "-c", "uvicorn engine.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
