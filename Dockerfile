FROM python:3.13-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH
RUN python -m venv /opt/venv
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN chmod -R a+rX /app/app

FROM base AS web
USER 11001:11011
CMD ["uvicorn", "app.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-proxy-headers", "--no-access-log"]

FROM base AS worker
COPY tools ./tools
RUN chmod -R a+rX /app/tools
USER 11003:11010
CMD ["python", "-m", "app.smtp"]

FROM debian:bookworm-slim AS queue
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postfix ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --chmod=0644 docker/main.cf /etc/postfix/main.cf
COPY --chmod=0644 docker/master.cf /etc/postfix/master.cf
CMD ["postfix", "start-fg"]
