# Образ песочницы Agent-OS. Сборка: agentos sandbox build
# Сеть при выполнении задач выключена, поэтому нужные инструменты ставим заранее.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends git build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pytest pytest-timeout ruff mypy py7zr pypdf python-docx openpyxl

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp

WORKDIR /work
