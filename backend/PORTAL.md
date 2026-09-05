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

Back up the control database and existing app/config first. Install `control.py`, `portal.py`, and `static/portal/*` together; the existing installers copy these files. Run `control.py init` under the service account to add the Portal tables before starting the new service. The schema additions retain existing account IDs, traffic totals, credentials and client APIs.

Use a dedicated full migration backup, including domain observations, probe configuration and protected key material. The existing routine `backup-control.sh` deliberately removes domain observations and does not copy `probe.json`; it is not sufficient by itself for a full migration rollback. Restore-test the dedicated backup before the production write window.

Provision DNS and HTTPS for `united.samutcheck.pro`, then add `deploy/nginx-portal.conf` to Nginx alongside the existing central configuration. Run `nginx -t` before reload. The Portal virtual host only exposes the Portal UI/API, and does not expose admin or node-agent APIs. Admin remains on its existing host.

`portal_origin` enables Portal routes and adds the United Portal admin page. Omit it to keep the previous admin/UI routes. Disabling Portal is not a reason to downgrade the database or delete added tables. No installer automatically buys mail service, changes DNS or enables the new virtual host.

Before inviting users, test real delivery to 163 and another provider, email link verification, login, reset, subscription import in Shadowrocket/Hiddify, and old-client authentication. Windows UI builds alone do not prove these integrations.

## Account and support behavior

- New or unclaimed account: enter `name#tag`, bind an email, then follow the link to set a password. As requested, knowledge of an unclaimed account identity is the bootstrap proof; email verification proves ownership of the newly supplied mailbox, not historic ownership of the VPN account. There is no migration-code handout or additional admin approval.
- Existing password: sign in first; binding/changing an email requires the current password. Reset goes to the verified mailbox only. Verification links expire after 30 minutes, work once and are not consumed by GET/email scanners.
- Password updates invalidate Portal and client login sessions. Existing subscription credentials continue working until explicitly revoked, so old clients do not need an update just to claim an account.
- Devices issues a Portal subscription credential. Hiddify receives the plain link; Shadowrocket receives the same link with `?format=base64`. Multiple installations sharing a credential cannot be identified as separate physical devices. Replacing the Portal link only revokes that link, not older links issued before Portal.
- Forgotten name / lost mailbox: user emails support. Use the admin account details and original account records to locate the account. A request email alone does not authorize changing somebody else's account. Do not ask for passwords or full subscription URLs by email.
- Admin can resend a pending verification email, send a password reset email, revoke subscription credentials, or disable the entire account. Old migration-code/password-display admin actions are disabled when Portal is enabled; legacy client APIs remain compatible.
- Replacing an account creates a new identity and disables the old account atomically. Selecting “keep remaining allowance” carries the old remaining amount instead of granting a fresh full plan plus the old amount. Without it the new account receives its configured allowance. Account replacement does not copy an unverified email address.
- Disabling sets all existing credentials inactive and removes sessions. Existing established proxy connections depend on node synchronization; the action is not a guarantee of instantaneous disconnect on every node.
- Node Why this / Specs are editable in the Portal admin page. Descriptions are escaped plain text; existing short line descriptions/multipliers remain controlled by the existing node management commands.

## Checks

```text
python backend/control.py self-test
python backend/check_portal.py
```

The Portal check uses a temporary database and mocked SMTP. It covers single-use/expired links, reset and email change, races, old credential compatibility, subscription rotation, HTTP cookie/CSRF/host guards, quota exhaustion, account replacement and rate limiting. No external email is sent.
