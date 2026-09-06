# United Portal

Portal runs in the existing control service with the same account, quota and node database. `backend/static/portal` is the real UI. The standalone design preview remains in the older workspace and is not a deployment source.

## Mail and support setup

1. Create a Resend account and verify `samutcheck.pro` using the DNS records supplied by Resend. Use `accounts@samutcheck.pro` as the sender; SMTP username is `resend`, and the SMTP password is a sending API key. Do not put it in Git or chat.
2. Save the key as `/etc/sam-control/mail-password`, readable only by the service account (`sam-control`, mode `0600`). Merge `deploy/portal-config.example.json` into the existing control configuration; do not replace the rest of the configuration.
3. Live DNS inspection on 2026-09-05 found `dns11.hichina.com` / `dns12.hichina.com` (Aliyun). Keep this DNS provider. Use ImprovMX forwarding for `support@samutcheck.pro` → `wangmianhao2020@163.com`, subject to account login and destination verification. Copy the actual MX/SPF records supplied by the service into Aliyun DNS, preserving any existing mail configuration; do not create two SPF records at the same hostname. The earlier Cloudflare Routing proposal would require a DNS hosting change and has not been applied.
4. Test receiving from a separate mailbox and replying. A normal reply to a forwarded message uses the destination mailbox identity (163), not `support@`. To reply as `support@`, configure an authenticated send-as identity in a mail client, or use a hosted mailbox that supports this domain. Portal sets `Reply-To: support@samutcheck.pro` on account emails.

References: [Resend SMTP](https://resend.com/docs/send-with-smtp), [domain verification](https://resend.com/docs/dashboard/domains/introduction), [ImprovMX DNS guides](https://help.improvmx.com/dns-configuration-guides). A forwarding address is not itself an authenticated outbound mailbox.

Without SMTP configuration, email actions return an explicit unavailable response. SMTP acceptance is recorded as acceptance, not proof of inbox delivery. No mailbox credentials, MX records or external services are created by the application.

## Deployment

The canonical checkout is now `sam-unified-mainline-20260827`, on `codex/unified-ui-portal-20260906`. It contains the 0.2.7 core, production's `mode=auto` subscription support, and the Portal integration previously tested in an isolated candidate. Build from this canonical checkout. Do not deploy the older `Sam‘s Private Shadowsocks` workspace or treat its candidate directory as the maintained source. See `docs/superpowers/reports/2026-09-06-unified-baseline.md` for verification and remaining release gates. Recheck live hashes before deployment; this local integration has not changed production.

Back up the control database and existing app/config first. Install `control.py`, `portal.py`, and `static/portal/*` together. The new schema retains historical account IDs, totals and credentials, but does not convert old balances into mounted plans. Accounts without an active plan cannot connect. Rehearse the account cutover and preserve a verified working management connection before switching the production backend. Do not deploy this schema as an unattended drop-in upgrade of the old quota system.

Use a dedicated full migration backup, including domain observations, probe configuration and protected key material. The existing routine `backup-control.sh` deliberately removes domain observations and does not copy `probe.json`; it is not sufficient by itself for a full migration rollback. Restore-test the dedicated backup before the production write window.

Provision DNS and HTTPS for `portal.samutcheck.pro`, then add `deploy/nginx-portal.conf` to Nginx alongside the existing central configuration. Run `nginx -t` before reload. The Portal virtual host only exposes the Portal UI/API, and does not expose admin or node-agent APIs. Admin remains on its existing host.

Production switched to `https://portal.samutcheck.pro` on 2026-09-06. `deploy/nginx-portal-ip.conf` now redirects the previous IP entry to this hostname; keep its IP certificate renewal enabled for HTTPS redirects. The domain certificate uses the existing Certbot webroot renewal timer and Nginx reload hook. The stable client entry `https://download.samutcheck.pro/portal` follows `portal_origin`; existing subscription URLs remain on `samutcheck.pro`. Users with an IP-host browser session sign in again on the new hostname.

`portal_origin` enables Portal routes and adds the United Portal admin page. Omit it to keep the previous admin/UI routes. Disabling Portal is not a reason to downgrade the database or delete added tables. No installer automatically buys mail service, changes DNS or enables the new virtual host.

Before inviting users, test real delivery to 163 and another provider, email link verification, login, reset, subscription import in Shadowrocket/Hiddify, and old-client authentication. Windows UI builds alone do not prove these integrations.

## Account and support behavior

### Resend Receiving

Portal SMTP uses the existing `mail` configuration. Keep its sending-only key separate from the full-access key required by the Receiving API. The production webhook endpoint is `https://portal.samutcheck.pro/portal-api/resend`; subscribe it to `email.received` and store the returned signing secret in a service-readable secret file. The Portal Nginx template permits 64 KiB for this endpoint while keeping ordinary API requests at 4 KiB.

```json
"resend_receive": {
  "api_key_file": "/etc/sam-control/resend-receive.key",
  "webhook_secret_file": "/etc/sam-control/resend-webhook.secret",
  "forward_to": "wangmianhao2020@163.com"
}
```

Only mail addressed to `support_email` is forwarded. Raw-body Svix HMAC verification and a five-minute timestamp tolerance precede API access. The Receiving API supplies the actual message; webhook text does not authorize replies or determine the forwarding destination. Invalid signatures are rejected. Transient API/transport failures return 503 for provider retry. Completed forwards and replies are recorded locally, with Resend idempotency keys covering uncertain responses within its 24-hour retention window.

The owner receives a plain-text preview and `original.eml`, which retains the original content and attachments. Original emails above 24 MiB generate a notice to view the full message in Resend Receiving, keeping memory use bounded on the small server. Admin previews show at most 10,000 characters and escape mail HTML. `/admin/portal` lists the latest 50 Support emails and provides a CSRF-protected reply form; replies come from `support_email` and target the stored reply address. Replying directly in the forwarded-to mailbox uses that mailbox's sender identity; use Admin to reply as Support. Identical reply text for the same received email is submitted once.

This adapter does not automatically answer incoming mail or modify accounts based on its content. Real delivery, receiving, forward/reply threading and registration/reset-link completion still require live acceptance after keys and the provider webhook are configured. Run `python backend/check_support.py` for the isolated signature, forwarding and authenticated HTTP checks; it sends no real mail.

- New or unclaimed account: enter `name#tag`, bind an email, then follow the link to set a password. As requested, knowledge of an unclaimed account identity is the bootstrap proof; email verification proves ownership of the newly supplied mailbox, not historic ownership of the VPN account. There is no migration-code handout or additional admin approval.
- Existing password: sign in first; binding/changing an email requires the current password. Reset goes to the verified mailbox only. Verification links expire after 30 minutes, work once and are not consumed by GET/email scanners.
- Password updates invalidate Portal and client login sessions. Existing subscription credentials continue working until explicitly revoked, so old clients do not need an update just to claim an account.
- Devices issues a separate named subscription for each installation. The HTTPS subscription document contains multiple `hysteria2://` node URIs; Shadowrocket uses its base64 representation. Copying a device's link to another installation shares that device identity. Rotate or revoke one link without affecting other devices; bulk subscription revocation also covers legacy third-party credentials.
- Forgotten name / lost mailbox: user emails support. Use the admin account details and original account records to locate the account. A request email alone does not authorize changing somebody else's account. Do not ask for passwords or full subscription URLs by email.
- Admin can resend a pending verification email, send a password reset email, revoke subscription credentials, or disable the entire account. Activation, credential-only session upgrades and migration claims return HTTP 410. Base-quota, account-expiry and migration-code actions cannot change account state.
- Replacing an account creates a new identity with no base allowance and disables the old account atomically. No balance or unverified email is transferred. Permanent deletion remains a separate operation after enabled nodes confirm the disabling revision.
- The first grant starts a 30-day plan; later grants append allowance without extending its end. Retrying the same grant request is idempotent. Expiry shows `-/- GB`; exhausting an active 200 GB plan shows `200/200 GB`. Accounts themselves do not expire.
- Disabling sets all existing credentials inactive and removes sessions. Existing established proxy connections depend on node synchronization; the action is not a guarantee of instantaneous disconnect on every node.
- Node Why this / Specs are editable in the Portal admin page. Descriptions are escaped plain text; existing short line descriptions/multipliers remain controlled by the existing node management commands.

## Node documentation measurements

`/docs/nodes` is a separate public page. `benchmark.py` uses existing non-billable probe credentials, measures ICMP RTT from the observer, HTTPS response time through the node, and a 1 MiB download from `https://download.samutcheck.pro/files/benchmark.bin`. Create that fixed-size random static file in `/srv/sam-download/` with mode `0644`; it needs no new Nginx route. Install `benchmark.py` and the `sam-benchmark.service` / timer after the schema and probe configuration are ready. The hourly job retains 48 hours; the page displays the last 24 hours with explicit gaps and missing data. A short download includes connection setup and is not a bandwidth-capacity test. The public source label must describe the actual observer location and network.

## Checks

Before retiring old accounts, back up the database and record each old account UID with its replacement UID in a private JSON manifest: `{"schema":1,"accounts":[{"old_uid":"...","replacement_uid":"..."}]}`. The replacement must already have a password and an enabled device; this tool transfers no allowance or credentials. Refresh the private protection file from the working client (`{"account_uid":"..."}`) before a cutover. Any mapping containing that protected UID is rejected before changes.

Run `python backend/retire_accounts.py --db <database> --manifest <mapping.json> --protect-file <protected-network.json>` to inspect the plan. `--action disable` revokes the old account's access. Only after every enabled node confirms the revocation, `--action delete` removes its database records. Reruns skip accounts already removed. Verify a replacement tunnel before changing the protected UID. This is a cutover tool, not an automatic background cleanup job.

```text
python backend/control.py self-test
python backend/check_portal.py
python backend/check_retirement.py
python backend/check_deployment.py
```

The Portal check uses a temporary database and mocked SMTP. It covers single-use/expired links, reset and email change, races, old credential compatibility, subscription rotation, HTTP cookie/CSRF/host guards, quota exhaustion, account replacement and rate limiting. No external email is sent.
