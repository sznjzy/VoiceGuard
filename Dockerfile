FROM python:3.12.10-slim@sha256:fd95fa221297a88e1cf49c55ec1828edd7c5a428187e67b5d1805692d11588db

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app

WORKDIR /app

RUN addgroup --system voiceguard && adduser --system --ingroup voiceguard voiceguard

COPY requirements.lock /app/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r /app/requirements.lock

COPY pyproject.toml alembic.ini /app/
COPY alembic /app/alembic
COPY src /app/src
COPY tests /app/tests
COPY samples /app/samples
COPY scripts /app/scripts

RUN chown -R voiceguard:voiceguard /app
USER voiceguard

EXPOSE 8000
CMD ["python", "scripts/run_demo.py", "--in-process"]
