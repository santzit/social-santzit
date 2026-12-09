# WAHA container setup (development)

Use the official WAHA Docker image when testing the WAHA gateway locally instead of the mock server. The Compose service definition (see `devel.yaml`) runs `devlikeapro/waha`, exposes the API on `<host>:30001`, and persists sessions under `waha_sessions` so QR scans survive container restarts.

## Required environment variables
Fill these in your `.env` or deployment environment before running `docker compose`:

| Variable | Description |
| --- | --- |
| `WAHA_API_KEY_PLAIN` | The plaintext API key you will send in `X-Api-Key` from Odoo. Keep it secret. |
| `WAHA_API_KEY_SHA512` | SHA512 hash of the same key, either `sha512:<hex>` or just the hex digest based on the WAHA version. The container expects the hash. |
| `WAHA_HOOK_URL` | HTTP URL where WAHA posts webhook events (default `http://odoo:8069/gateway/waha/support-hook/update`). |
| `WAHA_HOOK_EVENTS` | Comma-separated list of events (default `message.any,message.ack,message.edited,message.revoked,session.status`). |
| `WAHA_HOOK_HMAC_KEY` | SHA-512 HMAC secret that WAHA uses to sign webhook payloads (matches Odoo's `waha_security_key`). |
| `WAHA_WEBHOOK_BASE_URL` | Public Odoo base URL WAHA uses when it builds fallback webhook URLs (default `http://odoo:8069`). |
| `WAHA_DASHBOARD_USERNAME`, `WAHA_DASHBOARD_PASSWORD` | Credentials for the WAHA dashboard (default `admin/admin`). |

## Session setup
1. Start the container: `docker compose -f devel.yaml up -d waha`.
2. Visit `http://localhost:30001` (mapped port) and log in with the dashboard credentials.
3. Create the `support` session.
4. Scan the QR using WhatsApp on `+5547999177583`.
5. Ensure the session reaches `WORKING`/`CONNECTED`.
6. WAHA will automatically register the webhook defined in the Docker environment. If you prefer to register it manually, call `POST /api/sessions/support` with the webhook configuration that contains `events`, `url`, `hmac`, `customHeaders` (X-Odoo-Database = `devel`), and `retries`.
7. Confirm the webhook is posting to `http://odoo:8069/gateway/waha/support-hook/update` with the `X-Webhook-Hmac` header using the `support-secret` value.

## Odoo configuration
1. In Odoo's WAHA gateway record, set:
   - **WAHA API URL** → `http://waha:3000`
   - **WAHA API Token** → the plaintext API key (`WAHA_API_KEY_PLAIN`).
   - **WAHA Session Name** → `support`.
   - **WAHA Webhook Secret** → `support-secret` (HMAC key). This also fills `webhook_secret` for the generic gateway route.
   - **WAHA From Phone** → `+5547999177583`.
2. Press **Integrate Webhook** to trigger the `PUT /api/sessions/support` call that registers the webhook. The gateway becomes `integrated` only if WAHA accepts the configuration.
3. Send a WhatsApp message to `+5547999177583`. WAHA delivers an event to `/gateway/waha/support-hook/update`, and Odoo creates a Discuss channel tied to the `support` user.

## Troubleshooting
- Run `curl -H "X-Api-Key: <plain>" http://localhost:30001/api/sessions/support` to verify the session exists.
- Use `docker compose -f devel.yaml exec waha curl ...` to inspect webhook configuration from inside the container.
- The server logs are available inside `waha` container or by forwarding the WAHA logs.
