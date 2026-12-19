FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --create-home app
COPY pyproject.toml ./
COPY datadna ./datadna
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir .
COPY alembic.ini ./
COPY migrations ./migrations
RUN mkdir -p /app/artifacts && chown -R app:app /app/artifacts
USER app
CMD ["uvicorn", "datadna.api:app", "--host", "0.0.0.0", "--port", "8000"]
