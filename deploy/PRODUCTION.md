# Private VPS deployment

Status: production entry point and templates prepared; no VPS deployment has been performed. Host, staff domain, private network/VPN, certificate and SSH access must be supplied before installation. Stock semantics and real write responses still require supervised verification. Do not enable live FBS solely because unit tests pass.

## Architecture and constraints

One Python/Waitress process, four request threads, one JSON workspace, and an optional background worker. Requests that touch application state are serialized. A process lock prevents a second production instance or an offline maintenance command using the same workspace. This is a small-team deployment, not a horizontally scalable or high-availability service. Do not run multiple replicas or place the data folder on shared/NFS storage.

Waitress listens only on 127.0.0.1. Nginx terminates HTTPS on a private/VPN address and overwrites forwarded client headers. Staff must be on that private network. Never expose port 8765, use a wildcard trusted proxy, or publish the application before configuring VPN/firewall and TLS. Use Python 3.11+ on the VPS; this checkout was tested locally on Python 3.14.

## Installation checklist for the server operator

1. Create a dedicated unprivileged `nashr` system account. Place application code in `/opt/nashr`, owned by the deployment administrator and readable by the service. Exclude `.env*`, `data/`, `.venv/`, logs and screenshots from the source transfer. Use a reviewed release archive.
2. Create a fresh virtual environment in `/opt/nashr/.venv` and install `requirements.txt`. Never copy the Mac virtual environment to Linux.
3. Run `.venv/bin/python -B -m unittest discover -p 'test_*.py' -q` before installing the service. Tests use temporary data and mocked marketplace writes.
4. Create `/etc/nashr` and `/var/lib/nashr`. The state directory must belong to `nashr`, mode 0700. Install runtime configuration from `runtime.env.example` as `/etc/nashr/runtime.env`, root-owned mode 0600. Replace the example origin with the exact HTTPS address staff will use.
5. Provision marketplace credentials securely as `/etc/nashr/marketplace.env`, readable only by the service account (0600). Existing `UZUM_API_KEY`, per-shop `UZUM_API_KEY_<shopId>`, `OZON_CLIENT_ID`, and `OZON_API_KEY` names are supported. Process environment values override the credential file. Never include secret values in terminal arguments, chat or release archives.
6. For an existing workspace, stop the local app and transfer a consistent encrypted backup of the complete `data/` directory through the approved secure channel. This includes sensitive accounts and order data: obtain explicit authorization before copying it. Do not transplant only the catalog: drafts, mappings, histories and ledgers are related. Keep the original unchanged for rollback. Ensure all restored files belong to `nashr` with restrictive permissions.
7. If starting with a new workspace, create the first administrator offline: set `NASHR_DATA_DIR=/var/lib/nashr` and run `/opt/nashr/.venv/bin/python /opt/nashr/reset_password.py` as the service user. Password entry is hidden. The command refuses to run while the workspace service is active. There is no public registration.
8. Provision a valid TLS certificate for the staff hostname and private DNS/VPN. Fill in `nginx.conf.example`: private listen IP, domain, permitted subnet and certificate paths. DNS-based certificate issuance or a trusted internal CA can support a private-only endpoint; renewal must be arranged by the infrastructure operator. Verify `nginx -t` before reloading.
9. Install `nashr.service` under `/etc/systemd/system/`. Then run `systemctl daemon-reload` and `systemctl enable --now nashr`. These commands change the VPS and should only be run against the selected deployment target.
10. Check `systemctl status nashr`, sanitized service logs, and `https://YOUR-DOMAIN/healthz` over the VPN. Health must be 200 and show background/stock gates off initially. Without the configured Host, HTTPS, or permitted network, access must fail. Verify a second device outside the VPN cannot connect.

## Acceptance before enabling automation

- Sign in as admin; add a test staff account, verify staff cannot manage users, log out and verify the session is revoked. Staff can publish and manage marketplace workflows; these are intentionally shared workspace permissions, not read-only roles.
- Verify browsers receive HttpOnly, SameSite=Strict and Secure session cookies. Test CSRF rejection and the exact configured domain.
- Review drafts, UZS currency and no-VAT behavior without sending products. Preview and refresh controls may make marketplace read calls.
- Reboot/restart the service; confirm data remains, the health endpoint recovers and only one instance owns the workspace.
- Rehearse backup and restore on an isolated staging workspace with automation off and no production credentials. Use the same application version for the restore test.
- A technical owner must separately verify Uzum order decrements/cancellations, Ozon reservations and every stock-write acknowledgment against real cabinet state (Uzum must return every requested SKU and its exact amount; otherwise the app pauses), using an explicitly approved controlled SKU. The remaining race between marketplace read and write can still oversell; set operational stock buffers and alerts accordingly.
- `NASHR_STOCK_SYNC_VERIFIED=1` is an explicit gate, not proof by itself. It permits manual and automatic FBS sync only after the saved UI setting is also enabled. Keep it 0 until the above verification is recorded.
- `NASHR_BACKGROUND_SYNC=1` starts periodic work: FBS every five minutes when enabled and verified; catalog polling every fifteen minutes, which may also write prices when the saved price formula is enabled. Review saved flags before enabling. Restart the service after changing runtime environment variables.
- Manual publishing and price-send buttons remain real writes even with background work off. They require their existing UI confirmations. Do not use them as health checks.

## Operations, backups and rollback

- Monitor HTTPS `/healthz`, service restarts and operator-visible sync history. Health reports process availability, not marketplace connectivity, successful sync or database consistency. A stale sync timestamp or paused operation needs investigation even when health is green.
- The application suppresses request bodies, cookies and raw marketplace exceptions in production transport logs. Protect service logs and marketplace histories; do not forward business data to public logging tools.
- For a consistent backup, stop the service, take an encrypted snapshot of `/var/lib/nashr`, and restart. Store the encryption key separately, restrict access and define retention/offsite storage. No backup schedule or storage destination is configured by these templates.
- To restore, stop the service; retain the failed workspace for diagnosis; restore the entire verified snapshot with correct ownership; start with both automation gates off. Compare current marketplace state with restored histories before any retry. A restored history may predate successful marketplace writes: never blindly replay it.
- To roll back code, stop the service and restore the previous release. Do not roll back data automatically. Check data compatibility and reconcile pending marketplace writes first.
- Graceful SIGTERM waits for the current serialized operation. systemd allows 180 seconds; a forced kill still requires checking histories for uncertain outcomes. The request sent to a marketplace may have succeeded even if the process died before storing its response.
- JSON files use fsync plus atomic replacement, but changes across multiple files and remote APIs are not a single transaction. This and the unverified marketplace stock semantics remain operational limitations. For higher throughput or stronger transactional guarantees, migrate to a database and a durable job queue before scaling.

## References

- Waitress configuration: https://docs.pylonsproject.org/projects/waitress/en/stable/arguments.html
- Python `http.server` production warning: https://docs.python.org/3/library/http.server.html
- Admin workflow: ../qollanma/admin-kitob-sinxronlash.md
