#!/usr/bin/env bash
set -euo pipefail
umask 077
root=${CONTROL_PROJECT_ROOT:?}/playbooks/services/mailrelay
case "${1:-}" in
  ''|--help|-h)
    [[ $# -le 1 ]] || exit 2
    printf '%s\n' 'V4Z00 Mail Relay — WORK IN PROGRESS / IN ENTWICKLUNG' \
      'control mail-relay --path          Show installed source / Quellpfad anzeigen' \
      'control mail-relay --syntax-check  Check deployment syntax; no hosts changed / Nur Syntaxprüfung' \
      "Read / Anleitung: $root/README.md | $root/README.de.md" \
      'Deployment is a separate explicitly limited Ansible run. No secrets are accepted here.' ;;
  --path) [[ $# == 1 ]] || exit 2; printf '%s\n' "$root" ;;
  --syntax-check)
    [[ $# == 1 ]] || exit 2
    exec "${CONTROL_PROJECT_ROOT}/.venv/bin/ansible-playbook" -i localhost, --syntax-check "$root/ansible/deploy.yml" ;;
  *) printf '%s\n' 'Use control mail-relay --help.' >&2; exit 2 ;;
esac
