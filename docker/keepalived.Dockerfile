FROM mirror.gcr.io/library/debian@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
RUN apt-get update && apt-get install -y --no-install-recommends keepalived curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY docker/check-relay.sh /usr/local/bin/check-relay
RUN chmod 0755 /usr/local/bin/check-relay
CMD ["keepalived", "--dont-fork", "--log-console", "--use-file=/etc/keepalived/keepalived.conf"]
