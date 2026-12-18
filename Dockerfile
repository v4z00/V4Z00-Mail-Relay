FROM mirror.gcr.io/library/python@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3 AS base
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

FROM mirror.gcr.io/library/debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e AS queue
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postfix ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --chmod=0644 docker/main.cf /etc/postfix/main.cf
COPY --chmod=0644 docker/master.cf /etc/postfix/master.cf
CMD ["postfix", "start-fg"]
