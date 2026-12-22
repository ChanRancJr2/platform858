FROM python:3.12-slim-bookworm AS packages
COPY wheels/ /wheels/
RUN python -m venv /opt/env && \
    /opt/env/bin/python -m pip --isolated --disable-pip-version-check install \
    --no-index --find-links=/wheels --require-hashes --only-binary=:all: \
    --no-cache-dir --no-compile --no-deps -r /wheels/requirements.txt && \
    /opt/env/bin/python -m pip --isolated --disable-pip-version-check check

FROM python:3.12-slim-bookworm
COPY --from=packages /opt/env /opt/env
ENV PATH="/opt/env/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP858_ENV=isolated
COPY application/ /srv/
WORKDIR /srv/backend
USER 10001:10001
RUN python -c "from app import local_runtime as r; from app.main import create_app; import psycopg, uvicorn; r.check_release(r.ROOT)"
ENTRYPOINT ["python", "-m", "app.local_runtime"]
