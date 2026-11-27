# V4Z00 Mail Relay — Work in Progress

Run `bin/control mail-relay --help` for source location and syntax-check options.
The Update Checker installs the verified source under `playbooks/services/mailrelay`.
It does not deploy Docker containers, migrate clients or read SMTP credentials.
Read the English/German README there, provision native secrets through the
protected operator workflow, and review an explicitly limited deployment plan.
Live OAuth and VIP/failover acceptance remain open. This command accepts no free
playbook paths, shell parameters or credentials.

```json
{
  "schema_version": 1,
  "kind": "command",
  "ref": "mail-relay",
  "title": "Inspect the V4Z00 Mail Relay development add-on",
  "documented": true,
  "fields": [],
  "constraints": [],
  "sources": [
    "bin/control.d/mail-relay.json",
    "bin/control.d/mail-relay.sh",
    "playbooks/services/mailrelay/ansible/deploy.yml",
    "playbooks/services/mailrelay/compose.yml"
  ],
  "source_hashes": {
    "bin/control.d/mail-relay.json": "54234fd71de9d334ca484c86769056892c50e238502f42a62148981a688d0b50",
    "bin/control.d/mail-relay.sh": "4e6d2ba460e2f4382b812e97b4f68cef6a7689cb6c377ecb9c470474bb9578c9",
    "playbooks/services/mailrelay/ansible/deploy.yml": "98fc60c6586d5455dc7bccedd00fe49eff4218c6339e3525bb29af6bf6905376",
    "playbooks/services/mailrelay/compose.yml": "861d221e18eaa478b2363685d07dd5586201349b499d55c053a01d0e10c62a47"
  },
  "i18n": {
    "en": {
      "title": "Inspect the V4Z00 Mail Relay development add-on",
      "description": "# V4Z00 Mail Relay — Work in Progress\n\nRun `bin/control mail-relay --help` for source location and syntax-check options.\nThe Update Checker installs the verified source under `playbooks/services/mailrelay`.\nIt does not deploy Docker containers, migrate clients or read SMTP credentials.\nRead the English/German README there, provision native secrets through the\nprotected operator workflow, and review an explicitly limited deployment plan.\nLive OAuth and VIP/failover acceptance remain open. This command accepts no free\nplaybook paths, shell parameters or credentials.\n",
      "fields": {}
    },
    "de": {
      "title": "V4Z00 Mail Relay als Entwicklungs-Add-on prüfen",
      "description": "# V4Z00 Mail Relay — In Entwicklung\n\n`bin/control mail-relay --help` zeigt Quellpfad und Syntaxprüfung.\nDer Update Checker installiert geprüfte Quellen unter `playbooks/services/mailrelay`.\nEr startet keine Docker-Container, migriert keine Clients und liest keine SMTP-Zugänge.\nDort die README auf Englisch/Deutsch lesen, native Secrets über den geschützten\nBetriebsweg provisionieren und einen ausdrücklich begrenzten Deployment-Plan prüfen.\nOAuth-Rechte und VIP/Failover sind noch nicht abgenommen. Keine freien Playbook-\nPfade, Shellparameter oder Zugangsdaten als Argumente.\n",
      "fields": {}
    }
  }
}
```
