#!/bin/sh
set -eu
# Run in a new dedicated stack directory containing the project source.
# Only non-secret settings are passed. This command never reads a password.
docker build --target worker -t v4z00-mailrelay-worker:0.2.2 .
docker run --rm --user 0:0 --network none \
  -v "$PWD:/bootstrap" \
  -e SMTP_HOST=smtp.example.org -e SMTP_PORT=587 \
  -e SMTP_USERNAME=relay@example.org \
  -e SMTP_PASSWORD_FILE=/run/secrets/smtp_password \
  -e MAIL_FROM=relay@example.org -e ALLOWED_NETWORKS=192.0.2.10/32 \
  v4z00-mailrelay-worker:0.2.2 python -m tools.bootstrap
# Operator: securely provision secrets/egress/smtp_password (11004:11010, 0600),
# secrets/smtp.key and secrets/smtp.crt (11003:11010, 0600). No secret ENV/CLI.
# Before enabling web, provision secrets/web/admin_token (11001:11011, 0600).
# To enable account editing: docker compose --profile web --profile standalone up -d --build --wait
