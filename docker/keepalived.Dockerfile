FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends keepalived curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY docker/check-relay.sh /usr/local/bin/check-relay
RUN chmod 0755 /usr/local/bin/check-relay
CMD ["keepalived", "--dont-fork", "--log-console", "--use-file=/etc/keepalived/keepalived.conf"]
