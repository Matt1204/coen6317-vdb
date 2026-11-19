FROM python:3.12-slim

WORKDIR /srv/vdb
ENV PYTHONUNBUFFERED=1

COPY requirements.lock ./
RUN python -m pip install --no-cache-dir -r requirements.lock

COPY pyproject.toml ./
COPY src/ ./src/
RUN python -m pip install --no-cache-dir --no-deps .
