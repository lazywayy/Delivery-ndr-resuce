FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY backend ./backend
COPY frontend ./frontend
COPY evals ./evals
COPY docs ./docs
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini

EXPOSE 8000 8501 8502

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
