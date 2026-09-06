"""United Portal account service; shares the control plane database and credentials."""
import base64
import hashlib
import hmac
import html
import http.client
import http.cookies
import json
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
import threading
import urllib.parse
from contextlib import closing
from email.message import EmailMessage
from email.utils import parseaddr


SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_registrations (
 token_hash BLOB PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL,
 expires_at INTEGER NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_emails (
 account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
 email TEXT NOT NULL UNIQUE, verified_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_sessions (
 token_hash BLOB PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_mail_tokens (
 token_hash BLOB PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 email TEXT NOT NULL, purpose TEXT NOT NULL, password_snapshot BLOB,
 expires_at INTEGER NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_subscriptions (
 account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS portal_limits (
 key_hash BLOB NOT NULL, created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS portal_limits_key ON portal_limits(key_hash, created_at);
CREATE TABLE IF NOT EXISTS portal_audit (
 id INTEGER PRIMARY KEY, account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
 action TEXT NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_node_guides (
 node_id TEXT PRIMARY KEY REFERENCES nodes(id) ON DELETE CASCADE,
 why_text TEXT NOT NULL DEFAULT '', specs TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS node_benchmarks (
 node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
 sampled_at INTEGER NOT NULL, rtt_ms INTEGER, response_ms INTEGER, download_bps INTEGER,
 source TEXT NOT NULL, PRIMARY KEY(node_id, sampled_at)
);
CREATE TABLE IF NOT EXISTS support_inbox (
 email_id TEXT PRIMARY KEY, sender TEXT NOT NULL, reply_to TEXT NOT NULL,
 subject TEXT NOT NULL, message_id TEXT NOT NULL, body TEXT NOT NULL,
 received_at INTEGER NOT NULL, forwarded_at INTEGER, replied_at INTEGER
);
CREATE TABLE IF NOT EXISTS support_replies (
 email_id TEXT NOT NULL REFERENCES support_inbox(email_id), body_hash TEXT NOT NULL,
 sent_at INTEGER NOT NULL, PRIMARY KEY(email_id, body_hash)
);
"""


ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/portal.js': ('portal.js', 'text/javascript; charset=utf-8'),
    '/Geist-Variable.woff2': ('Geist-Variable.woff2', 'font/woff2'),
    '/docs/nodes': ('docs.html', 'text/html; charset=utf-8'),
    '/docs.js': ('docs.js', 'text/javascript; charset=utf-8'),
    '/docs.css': ('docs.css', 'text/css; charset=utf-8'),
}


class Error(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def email_address(value):
    if not isinstance(value, str) or len(value) > 254 or not re.fullmatch(
        r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}", value
    ) or '..' in value:
        raise Error('Enter a valid email address.')
    return value.lower()


def invalidate(db, account_id):
    for table in ('portal_sessions', 'portal_mail_tokens'):
        db.execute(f'DELETE FROM {table} WHERE account_id = ?', (account_id,))


class Portal:
    # ponytail: one mail operation per process; use a worker queue above friend-group volume.
    support_lock = threading.Lock()

    def __init__(self, core, cfg, master_key):
        self.core, self.cfg, self.key = core, cfg, master_key
        self.origin = cfg['portal_origin']
        parsed = urllib.parse.urlsplit(self.origin)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.netloc != parsed.hostname or parsed.path or parsed.query or parsed.fragment:
            raise ValueError('portal_origin must be an HTTPS origin without a port or path')
        self.host = parsed.hostname
        if self.host in {cfg.get('api_host'), cfg.get('admin_host'), cfg.get('download_host')}:
            raise ValueError('Portal must use a separate host')
        self.support = email_address(cfg.get('support_email', 'support@samutcheck.pro'))
        self.assets = os.path.join(os.path.dirname(__file__), 'static', 'portal')

    def db(self):
        return closing(self.core.db_connect(self.cfg['db']))

    def audit(self, db, account_id, action):
        db.execute('INSERT INTO portal_audit(account_id, action, created_at) VALUES (?, ?, ?)', (account_id, action, int(time.time())))

    def limit(self, *keys, maximum=5):
        now = int(time.time())
        with self.db() as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM portal_limits WHERE created_at <= ?', (now - 3600,))
            hashes = [self.core.secret_hash(key) for key in keys]
            for key in hashes:
                count = db.execute('SELECT COUNT(*) FROM portal_limits WHERE key_hash = ?', (key,)).fetchone()[0]
                if count >= maximum:
                    raise Error('Too many attempts. Try again in an hour.', 429)
            for key in hashes:
                db.execute('INSERT INTO portal_limits VALUES (?, ?)', (key, now))

    def identity(self, value):
        if not isinstance(value, str):
            raise Error('Enter your account name and #tag.')
        try:
            name, tag = self.core.parse_identity(value.replace(' #', '#').strip())
        except self.core.ActivationError:
            raise Error('Enter your account name and #tag.') from None
        with self.db() as db:
            return db.execute('SELECT * FROM accounts WHERE name = ? AND tag = ? AND enabled = 1', (name, tag)).fetchone()

    def mail_ready(self):
        settings = self.cfg.get('mail', {})
        return all(settings.get(key) for key in ('host', 'username', 'password_file', 'from'))

    def support_ready(self):
        return all(self.cfg.get('resend_receive', {}).get(key) for key in ('api_key_file', 'webhook_secret_file', 'forward_to'))

    def resend_api(self, path, data=None, idempotency=None):
        try:
            with open(self.cfg['resend_receive']['api_key_file'], encoding='utf-8') as source:
                key = source.read().strip()
            headers = {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json', 'User-Agent': 'UnitedPortal/1.0'}
            if idempotency:
                headers['Idempotency-Key'] = idempotency
            connection = http.client.HTTPSConnection('api.resend.com', timeout=12)
            try:
                connection.request('POST' if data is not None else 'GET', path, json.dumps(data).encode() if data is not None else None, headers)
                response = connection.getresponse()
                raw = response.read(2 * 1024 ** 2 + 1)
                if response.status not in (200, 201) or len(raw) > 2 * 1024 ** 2:
                    raise ValueError
                result = json.loads(raw)
                if not isinstance(result, dict):
                    raise ValueError
                return result
            finally:
                connection.close()
        except (OSError, http.client.HTTPException, ValueError, KeyError):
            raise Error('Resend is unavailable. Please retry later.', 503) from None

    def receive_support(self, raw, headers, timestamp=None):
        if not self.support_ready():
            raise Error('Support receiving is not configured.', 503)
        now = int(time.time()) if timestamp is None else timestamp
        try:
            with open(self.cfg['resend_receive']['webhook_secret_file'], encoding='ascii') as source:
                secret = source.read().strip()
            event_id, sent_at, signatures = (headers[name] for name in ('svix-id', 'svix-timestamp', 'svix-signature'))
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', event_id) or not re.fullmatch(r'[0-9]{1,12}', sent_at) or abs(now - int(sent_at)) > 300 or len(signatures) > 2048 or not secret.startswith('whsec_'):
                raise ValueError
            key = base64.b64decode(secret[6:] + '=' * (-len(secret[6:]) % 4), validate=True)
            if len(key) < 16:
                raise ValueError
            expected = base64.b64encode(hmac.digest(key, (event_id + '.' + sent_at + '.').encode() + raw, 'sha256')).decode()
            if not any(hmac.compare_digest(signature, 'v1,' + expected) for signature in signatures.split()):
                raise ValueError
            event = json.loads(raw)
            if not isinstance(event, dict):
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            raise Error('Invalid webhook signature.', 403) from None
        if event.get('type') != 'email.received':
            return {'ignored': True}
        data = event.get('data')
        email_id = data.get('email_id') if isinstance(data, dict) else None
        if not isinstance(email_id, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', email_id):
            raise Error('Invalid received email.')
        if not self.support_lock.acquire(blocking=False):
            raise Error('Mail processing is busy. Retry later.', 503)
        try:
            with self.db() as db:
                existing = db.execute('SELECT forwarded_at FROM support_inbox WHERE email_id = ?', (email_id,)).fetchone()
            if existing and existing['forwarded_at'] is not None:
                return {'ok': True}
            mail = self.resend_api('/emails/receiving/' + email_id + '?html_format=cid')
            recipients = mail.get('to')
            if mail.get('id') != email_id or not isinstance(recipients, list) or any(not isinstance(value, str) for value in recipients):
                raise Error('Invalid received email metadata.', 503)
            if self.support not in [parseaddr(value)[1].lower() for value in recipients]:
                return {'ignored': True}
            if not isinstance(mail.get('from'), str):
                raise Error('Invalid sender address.')
            sender = email_address(parseaddr(mail['from'])[1])
            reply_to = mail.get('reply_to') or [sender]
            if not isinstance(reply_to, list) or not isinstance(reply_to[0], str):
                raise Error('Invalid reply address.')
            reply_to = email_address(parseaddr(reply_to[0])[1])
            subject = ' '.join(str(mail.get('subject') or '(no subject)').splitlines())[:200]
            message_id = mail.get('message_id', '')
            if not isinstance(message_id, str) or message_id and not re.fullmatch(r'<[^<>\s]{1,990}>', message_id):
                raise Error('Invalid email message ID.')
            body = mail.get('text') or 'HTML-only email. Open the original message in the forwarded email.'
            if not isinstance(body, str):
                raise Error('Invalid email body.')
            body = body[:10000]
            with self.db() as db:
                db.execute('INSERT OR IGNORE INTO support_inbox(email_id,sender,reply_to,subject,message_id,body,received_at) VALUES (?,?,?,?,?,?,?)',
                           (email_id, sender, reply_to, subject, message_id, body, now))
            attachment = self.support_original(mail)
            text = 'From: ' + sender + '\nReply address: ' + reply_to + '\n\n' + body + '\n\n'
            text += ('The complete email, including attachments, is attached as original.eml.' if attachment else 'The original exceeds the 24 MiB automatic forwarding limit. View it in Resend Receiving: https://resend.com/emails')
            text += '\nReply as Support: ' + self.cfg['admin_origin'] + '/admin/portal#support-' + email_id
            forwarded = {'from':self.support, 'to':[email_address(self.cfg['resend_receive']['forward_to'])], 'reply_to':reply_to,
                         'subject':'[Support] ' + subject, 'text':text}
            if attachment:
                forwarded['attachments'] = [attachment]
            sent = self.resend_api('/emails', forwarded, 'support-forward/' + email_id)
            if not isinstance(sent.get('id'), str):
                raise Error('Resend did not accept the forwarded email.', 503)
            with self.db() as db:
                db.execute('UPDATE support_inbox SET forwarded_at = ? WHERE email_id = ?', (now, email_id))
                self.audit(db, None, 'support-forwarded:' + email_id)
            return {'ok': True}
        finally:
            self.support_lock.release()

    def support_original(self, mail):
        try:
            url = urllib.parse.urlsplit(mail['raw']['download_url'])
            if url.scheme != 'https' or not url.hostname or not url.hostname.endswith(('.resend.com', '.cloudfront.net')) or url.port not in (None, 443) or url.username or url.password or url.fragment:
                raise ValueError
            connection = http.client.HTTPSConnection(url.hostname, timeout=12)
            try:
                connection.request('GET', urllib.parse.urlunsplit(('', '', url.path, url.query, '')))
                response = connection.getresponse()
                if response.status != 200:
                    raise ValueError
                limit = 24 * 1024 ** 2
                if int(response.getheader('Content-Length', '0')) > limit:
                    return None
                raw = response.read(limit + 1)
                if len(raw) > limit:
                    return None
                if not raw:
                    raise ValueError
                return {'filename':'original.eml', 'content':base64.b64encode(raw).decode(), 'content_type':'message/rfc822'}
            finally:
                connection.close()
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            raise Error('Original email is unavailable. Retry later.', 503) from None

    def reply_support(self, email_id, body):
        if not self.support_ready():
            raise Error('Support receiving is not configured.', 503)
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= 2000 or any(ord(char) < 32 and char not in '\n\r\t' for char in body):
            raise Error('回复正文须为 1–2000 字。')
        body = body.strip()
        digest = hashlib.sha256(body.encode()).hexdigest()
        if not self.support_lock.acquire(blocking=False):
            raise Error('邮件正在处理，请稍后重试。', 503)
        try:
            with self.db() as db:
                row = db.execute('SELECT * FROM support_inbox WHERE email_id = ?', (email_id,)).fetchone()
                if not row:
                    raise Error('来信不存在。', 404)
                if db.execute('SELECT 1 FROM support_replies WHERE email_id = ? AND body_hash = ?', (email_id, digest)).fetchone():
                    return '相同回复已提交，请勿重复发送。'
            sent = self.resend_api('/emails', {'from':self.support, 'to':[row['reply_to']], 'reply_to':self.support,
                'subject':'Re: ' + row['subject'], 'text':body, 'headers':{'In-Reply-To':row['message_id'], 'References':row['message_id']} if row['message_id'] else {}},
                'support-reply/' + email_id + '/' + digest)
            if not isinstance(sent.get('id'), str):
                raise Error('Resend did not accept the reply.', 503)
            with self.db() as db:
                now = int(time.time())
                db.execute('INSERT INTO support_replies VALUES (?,?,?)', (email_id, digest, now))
                db.execute('UPDATE support_inbox SET replied_at = ? WHERE email_id = ?', (now, email_id))
                self.audit(db, None, 'support-replied:' + email_id)
            return '回复已交给 Resend，发件人为 ' + self.support + '。'
        finally:
            self.support_lock.release()

    def send_mail(self, recipient, token):
        if not self.mail_ready():
            raise Error('Email service is not configured. Contact support.', 503)
        settings = self.cfg['mail']
        message = EmailMessage()
        message['From'] = email_address(settings['from'])
        message['To'] = email_address(recipient)
        message['Reply-To'] = self.support
        message['Subject'] = 'United Portal — verify your account'
        message.set_content('Open this link to verify your email or set your password:\n\n'
                            + self.origin + '/#verify=' + token
                            + '\n\nThis link expires in 30 minutes and works once. If you did not request it, ignore this email.\n'
                            + 'Support: ' + self.support + '\n')
        try:
            with open(settings['password_file'], encoding='utf-8') as source:
                password = source.read().strip()
            port = int(settings.get('port', 465))
            context = ssl.create_default_context()
            if port == 465:
                client = smtplib.SMTP_SSL(settings['host'], port, timeout=10, context=context)
            else:
                client = smtplib.SMTP(settings['host'], port, timeout=10)
            with client:
                if port != 465:
                    client.starttls(context=context)
                client.login(settings['username'], password)
                if client.send_message(message):
                    raise OSError('recipient rejected')
        except (OSError, smtplib.SMTPException, ValueError):
            raise Error('Email could not be sent. Please try again later.', 503) from None

    def request_mail(self, account_id, email, purpose, expected_password=None):
        email = email_address(email)
        if purpose not in ('claim', 'reset', 'email'):
            raise Error('Invalid email request.')
        if not self.mail_ready():
            raise Error('Email service is not configured. Contact support.', 503)
        self.limit('mail-account:' + str(account_id), 'mail-to:' + email)
        token, now = secrets.token_urlsafe(32), int(time.time())
        token_hash = self.core.secret_hash(token)
        with self.db() as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM accounts WHERE id = ? AND enabled = 1', (account_id,)).fetchone()
            bound = db.execute('SELECT email FROM portal_emails WHERE account_id = ?', (account_id,)).fetchone()
            if not row or (purpose == 'claim' and (row['password_hash'] is not None or bound)):
                raise Error('Account setup is no longer available.', 409)
            if expected_password is not None and row['password_hash'] != expected_password:
                raise Error('Please sign in again.', 401)
            if purpose == 'reset' and (not bound or bound['email'] != email):
                raise Error('No verified email is available for this account.', 409)
            db.execute('DELETE FROM portal_mail_tokens WHERE expires_at <= ?', (now,))
            db.execute('INSERT INTO portal_mail_tokens VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (token_hash, account_id, email, purpose, row['password_hash'], now + 1800, now))
        try:
            self.send_mail(email, token)
        except Exception:
            with self.db() as db:
                db.execute('DELETE FROM portal_mail_tokens WHERE token_hash = ?', (token_hash,))
            raise
        with self.db() as db:
            self.audit(db, account_id, purpose + '-email-accepted-by-smtp')

    def register(self, name, email):
        if not isinstance(name, str) or not self.core.ACCOUNT_RE.fullmatch(name):
            raise Error('Enter a valid account name.')
        email = email_address(email)
        if not self.mail_ready():
            raise Error('Email service is not configured. Contact support.', 503)
        self.limit('register-name:' + name, 'mail-to:' + email)
        token, now = secrets.token_urlsafe(32), int(time.time())
        digest = self.core.secret_hash(token)
        with self.db() as db, db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM accounts WHERE name = ?', (name,)).fetchone() or db.execute('SELECT 1 FROM portal_emails WHERE email = ?', (email,)).fetchone():
                raise Error('Account name or email is already in use. Sign in or use another.', 409)
            db.execute('DELETE FROM portal_registrations WHERE expires_at <= ?', (now,))
            db.execute('INSERT INTO portal_registrations VALUES (?, ?, ?, ?, ?)', (digest, name, email, now + 1800, now))
        try:
            self.send_mail(email, token)
        except Exception:
            with self.db() as db:
                db.execute('DELETE FROM portal_registrations WHERE token_hash = ?', (digest,))
            raise

    def finish_mail(self, token, password):
        if not isinstance(token, str) or not self.core.TOKEN_RE.fullmatch(token):
            raise Error('This link is invalid or expired.')
        token_hash, now = self.core.secret_hash(token), int(time.time())
        with self.db() as db:
            record = db.execute('SELECT * FROM portal_mail_tokens WHERE token_hash = ? AND expires_at > ?', (token_hash, now)).fetchone()
            registration = db.execute('SELECT * FROM portal_registrations WHERE token_hash = ? AND expires_at > ?', (token_hash, now)).fetchone()
        if registration:
            salt, digest = self.core.password_record(self.core.validate_new_password(password))
            with self.db() as db, db:
                db.execute('BEGIN IMMEDIATE')
                registration = db.execute('SELECT * FROM portal_registrations WHERE token_hash = ? AND expires_at > ?', (token_hash, int(time.time()))).fetchone()
                if not registration:
                    raise Error('This link is invalid or expired.')
                if db.execute('SELECT 1 FROM accounts WHERE name = ?', (registration['name'],)).fetchone() or db.execute('SELECT 1 FROM portal_emails WHERE email = ?', (registration['email'],)).fetchone():
                    raise Error('Account name or email is already in use.', 409)
                tag = self.core.allocate_tag(db)
                account_id = db.execute('INSERT INTO accounts(name, tag, account_uid, quota_bytes, created_at) VALUES (?, ?, ?, 0, ?)',
                                        (registration['name'], tag, self.core.new_account_uid(db), now)).lastrowid
                self.core.store_account_password(db, account_id, salt, digest, now, True)
                db.execute('INSERT INTO portal_emails VALUES (?, ?, ?)', (account_id, registration['email'], now))
                db.execute('DELETE FROM portal_registrations WHERE name = ? OR email = ?', (registration['name'], registration['email']))
                self.audit(db, account_id, 'registration-completed')
                return registration['name'] + '#' + tag
        if not record:
            raise Error('This link is invalid or expired.')
        salt, digest = self.core.password_record(self.core.validate_new_password(password)) if record['purpose'] != 'email' else (None, None)
        with self.db() as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT t.*, a.password_hash, a.enabled FROM portal_mail_tokens t JOIN accounts a ON a.id = t.account_id WHERE t.token_hash = ? AND t.expires_at > ?', (token_hash, int(time.time()))).fetchone()
            if not row or not row['enabled'] or row['password_hash'] != row['password_snapshot']:
                raise Error('This link is invalid or expired.')
            bound = db.execute('SELECT email FROM portal_emails WHERE account_id = ?', (row['account_id'],)).fetchone()
            if row['purpose'] == 'claim' and (bound or row['password_hash'] is not None):
                raise Error('This account has already been claimed.', 409)
            if row['purpose'] == 'reset' and (not bound or bound['email'] != row['email']):
                raise Error('This link is invalid or expired.')
            try:
                db.execute('INSERT INTO portal_emails VALUES (?, ?, ?) ON CONFLICT(account_id) DO UPDATE SET email = excluded.email, verified_at = excluded.verified_at', (row['account_id'], row['email'], now))
            except sqlite3.IntegrityError:
                raise Error('This email is already bound to an account.', 409) from None
            if digest is not None:
                self.core.store_account_password(db, row['account_id'], salt, digest, now, row['purpose'] == 'claim')
            invalidate(db, row['account_id'])
            self.audit(db, row['account_id'], row['purpose'] + '-completed')
            account = db.execute('SELECT name, tag FROM accounts WHERE id = ?', (row['account_id'],)).fetchone()
            return account['name'] + '#' + account['tag']

    def login(self, identity, password):
        row = self.identity(identity)
        verified = self.core.account_password_credentials(self.cfg['db'], row['name'] if row else '', row['tag'] if row else '', password)
        if not verified:
            raise Error('Incorrect account name or password.', 401)
        token, now = secrets.token_urlsafe(32), int(time.time())
        with self.db() as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT password_hash, enabled FROM accounts WHERE id = ?', (verified[0],)).fetchone()
            if not current or not current['enabled'] or current['password_hash'] != verified[1]:
                raise Error('Please sign in again.', 401)
            db.execute('DELETE FROM portal_sessions WHERE expires_at <= ?', (now,))
            db.execute('INSERT INTO portal_sessions VALUES (?, ?, ?)', (self.core.secret_hash(token), verified[0], now + 604800))
        return token

    def session(self, token):
        with self.db() as db:
            row = db.execute('SELECT a.* FROM portal_sessions s JOIN accounts a ON a.id = s.account_id WHERE s.token_hash = ? AND s.expires_at > ? AND a.enabled = 1', (self.core.secret_hash(token), int(time.time()))).fetchone()
        if not row:
            raise Error('Please sign in.', 401)
        return row

    def csrf(self, token):
        return hmac.new(self.key, ('portal-csrf:' + token).encode(), hashlib.sha256).hexdigest()

    def subscription(self, account_id, rotate=False, expected_password=None, device_id=None, name=None):
        if name is not None and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.isprintable()):
            raise Error('Device name must contain 1–64 printable characters.')
        with self.db() as db, db:
            db.execute('BEGIN IMMEDIATE')
            account = db.execute('SELECT enabled, password_hash FROM accounts WHERE id = ?', (account_id,)).fetchone()
            if not account or not account['enabled']:
                raise Error('Account is disabled.', 403)
            if expected_password is not None and account['password_hash'] != expected_password:
                raise Error('Please sign in again.', 401)
            current = None
            if device_id is not None:
                current = db.execute('SELECT p.device_id, d.enabled, d.display_name FROM portal_subscriptions p JOIN devices d ON d.id = p.device_id WHERE p.account_id = ? AND p.device_id = ?', (account_id, device_id)).fetchone()
                if not current:
                    raise Error('Subscription device not found.', 404)
            elif name is None:
                current = db.execute('SELECT p.device_id, d.enabled, d.display_name FROM portal_subscriptions p JOIN devices d ON d.id = p.device_id WHERE p.account_id = ? ORDER BY d.enabled DESC, d.activated_at DESC LIMIT 1', (account_id,)).fetchone()
            if current and not current['enabled'] and not rotate:
                raise Error('Subscription access was revoked. Contact support.', 403)
            if current and not rotate:
                device_id = current['device_id']
            else:
                if current:
                    db.execute('UPDATE devices SET enabled = 0 WHERE id = ?', (current['device_id'],))
                self.core.require_device_capacity(db, account_id)
                device_id = 'portal_' + secrets.token_urlsafe(18)
                credential = self.subscription_credential(device_id)
                display_name = name.strip() if name is not None else current['display_name'] if current else 'Subscription device'
                db.execute('INSERT INTO devices(id, account_id, platform, credential_hash, activated_at, display_name) VALUES (?, ?, ?, ?, ?, ?)', (device_id, account_id, 'subscription', self.core.secret_hash(credential), int(time.time()), display_name))
                db.execute('INSERT INTO portal_subscriptions(account_id, device_id) VALUES (?, ?)', (account_id, device_id))
                self.core.next_auth_revision(db)
                self.audit(db, account_id, 'subscription-rotated' if current else 'subscription-created')
        return 'https://' + self.cfg['api_host'] + '/v1/sub/' + self.subscription_credential(device_id)

    def subscription_credential(self, device_id):
        return base64.urlsafe_b64encode(hmac.new(self.key, ('portal-sub:' + device_id).encode(), hashlib.sha256).digest()).rstrip(b'=').decode()

    def device_action(self, account_id, device_id, action, name=None, expected_password=None):
        if action not in ('revoke', 'rename'):
            raise Error('Invalid device action.')
        if action == 'rename' and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 64 or not name.isprintable()):
            raise Error('Device name must contain 1–64 printable characters.')
        with self.db() as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT enabled, password_hash FROM accounts WHERE id = ?', (account_id,)).fetchone()
            if not current or not current['enabled'] or (expected_password is not None and current['password_hash'] != expected_password):
                raise Error('Please sign in again.', 401)
            if not db.execute('SELECT 1 FROM devices WHERE id = ? AND account_id = ?', (device_id, account_id)).fetchone():
                raise Error('Device not found.', 404)
            if action == 'rename':
                db.execute('UPDATE devices SET display_name = ? WHERE id = ?', (name.strip(), device_id))
            else:
                db.execute('UPDATE devices SET enabled = 0 WHERE id = ?', (device_id,))
                db.execute('DELETE FROM account_sessions WHERE device_id = ?', (device_id,))
                self.core.next_auth_revision(db)
            self.audit(db, account_id, 'device-' + action + ':' + device_id)

    def documentation(self):
        timestamp = int(time.time())
        nodes = []
        with self.db() as db:
            maintenance = self.core.maintenance_enabled(db)
            for row in db.execute('SELECT n.*, g.why_text, g.specs FROM nodes n LEFT JOIN portal_node_guides g ON g.node_id = n.id WHERE n.enabled = 1 ORDER BY n.selectable DESC, n.priority, n.display_name'):
                rate = self.core.node_usage_rate(db, row['id'], timestamp)
                multiplier = 10 if rate is None else rate['multiplier_tenths']
                nodes.append({key: row[key] for key in ('id', 'display_name', 'line_description')} | {
                    'available': self.core.node_availability(row, timestamp, maintenance)['available'],
                    'usage_multiplier_tenths': multiplier, 'why': row['why_text'] or '', 'specs': row['specs'] or '',
                    'measurements': [dict(item) for item in db.execute('SELECT sampled_at, rtt_ms, response_ms, download_bps, source FROM node_benchmarks WHERE node_id = ? AND sampled_at >= ? ORDER BY sampled_at DESC LIMIT 96', (row['id'], timestamp - 86400))],
                })
        return {'generated_at': timestamp, 'nodes': nodes}

    def profile(self, account, token):
        with self.db() as db:
            _, start, end, _, _, charged, _, quota, reason = self.core.account_billing_state(db, account['id'], int(time.time()))
            data = {'account': {'display_name': account['name'] + ' #' + account['tag']},
                    'subscription': {'used_bytes': charged // 10, 'quota_bytes': quota, 'period_start': start, 'period_end': end, 'status': reason or 'active'}}
            bound = db.execute('SELECT email FROM portal_emails WHERE account_id = ?', (account['id'],)).fetchone()
            guides = {row['node_id']: dict(row) for row in db.execute('SELECT * FROM portal_node_guides')}
            data['devices'] = [dict(row) for row in db.execute('SELECT d.id, d.display_name, d.platform, d.enabled, d.activated_at, d.last_seen_at, d.last_profile_at, p.device_id IS NOT NULL AS subscription FROM devices d LEFT JOIN portal_subscriptions p ON p.device_id = d.id WHERE d.account_id = ? ORDER BY d.enabled DESC, d.activated_at DESC', (account['id'],))]
        routes = self.core.admin_overview(self.cfg['db'])['nodes']
        data.update(email=bound['email'] if bound else None, csrf=self.csrf(token), support=self.support,
                    nodes=[{key: row[key] for key in ('id', 'display_name', 'line_description', 'available')} | {'usage_multiplier_tenths': row['current_rate']['multiplier_tenths'] if 'current_rate' in row else row['usage_multiplier_tenths'], 'why': guides.get(row['id'], {}).get('why_text', ''), 'specs': guides.get(row['id'], {}).get('specs', '')} for row in routes])
        return data

    def cookie(self, token=''):
        return '__Host-sam_portal=' + token + '; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=' + ('604800' if token else '0')

    def disable(self, db, account_id):
        if db.execute('UPDATE accounts SET enabled = 0 WHERE id = ?', (account_id,)).rowcount != 1:
            raise Error('Account not found.')
        if hasattr(self.core, 'next_auth_revision'):
            db.execute('UPDATE accounts SET disabled_at = ?, disabled_revision = ? WHERE id = ?',
                       (int(time.time()), self.core.next_auth_revision(db), account_id))
        db.execute('UPDATE devices SET enabled = 0 WHERE account_id = ?', (account_id,))
        db.execute('DELETE FROM account_sessions WHERE account_id = ?', (account_id,))
        db.execute('DELETE FROM migration_codes WHERE account_id = ?', (account_id,))
        invalidate(db, account_id)
        self.audit(db, account_id, 'admin-account-disabled')

    def admin_action(self, action, form):
        if action == 'support-reply':
            return self.reply_support(form.get('email_id', ''), form.get('body', ''))
        now = int(time.time())
        if action == 'node-guide':
            why, specs = form.get('why', ''), form.get('specs', '')
            if any(len(value) > 2000 or any(ord(char) < 32 and char not in '\n\r\t' for char in value) for value in (why, specs)):
                raise Error('介绍每项最多 2000 字。')
            with self.db() as db:
                if not db.execute('SELECT 1 FROM nodes WHERE id = ?', (form.get('node_id'),)).fetchone():
                    raise Error('节点不存在。')
                db.execute('INSERT INTO portal_node_guides VALUES (?, ?, ?) ON CONFLICT(node_id) DO UPDATE SET why_text = excluded.why_text, specs = excluded.specs', (form['node_id'], why, specs))
                self.audit(db, None, 'admin-node-guide:' + form['node_id'])
            return '节点介绍已更新。'
        if action == 'create':
            name = form.get('name', '')
            if not self.core.ACCOUNT_RE.fullmatch(name):
                raise Error('账号名称无效。')
            if form.get('transfer') == 'yes':
                raise Error('旧余额不承接。新账号从 -/- GB 开始。')
            replacement = int(form.get('replace_id') or '0')
            with self.db() as db, db:
                db.execute('BEGIN IMMEDIATE')
                if db.execute('SELECT 1 FROM accounts WHERE name = ?', (name,)).fetchone():
                    raise Error('请使用新的账号名称。')
                tag = self.core.allocate_tag(db)
                if replacement:
                    old = db.execute('SELECT * FROM accounts WHERE id = ? AND enabled = 1', (replacement,)).fetchone()
                    if not old:
                        raise Error('原账号不存在或已停用。')
                    self.disable(db, replacement)
                columns = ['name', 'tag', 'quota_bytes', 'created_at', 'expires_at']
                values = [name, tag, 0, now, None]
                if hasattr(self.core, 'new_account_uid'):
                    columns.append('account_uid')
                    values.append(self.core.new_account_uid(db))
                cursor = db.execute('INSERT INTO accounts(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in values) + ')', values)
                account_id = cursor.lastrowid
                self.audit(db, account_id, 'admin-account-created' + (':replaces:' + str(replacement) if replacement else ''))
            return '账号已创建：' + name + '#' + tag + '。无基础额度；挂载后激活 30 天套餐。用户可在 Portal 绑定邮箱设置密码。'
        account_id = int(form.get('account_id', '0'))
        with self.db() as db:
            bound = db.execute('SELECT email FROM portal_emails WHERE account_id = ?', (account_id,)).fetchone()
            pending = db.execute('SELECT email, purpose FROM portal_mail_tokens WHERE account_id = ? AND expires_at > ? ORDER BY created_at DESC LIMIT 1', (account_id, now)).fetchone()
        if action == 'reset':
            if not bound:
                raise Error('账号尚未验证邮箱，不能发送重置邮件。')
            self.request_mail(account_id, bound['email'], 'reset')
            return '重置邮件已交给发信服务；用户完成重置后旧登录会话失效。'
        if action == 'resend':
            if not pending:
                raise Error('没有待验证请求，请用户在 Portal 重新提交。')
            self.request_mail(account_id, pending['email'], pending['purpose'])
            return '验证邮件已重新发送。'
        if action == 'disable':
            with self.db() as db, db:
                db.execute('BEGIN IMMEDIATE')
                self.disable(db, account_id)
            return '账号、登录会话及订阅凭据已吊销；节点按控制面同步结果拒绝认证。'
        if action == 'revoke-subscriptions':
            with self.db() as db, db:
                db.execute('BEGIN IMMEDIATE')
                db.execute("UPDATE devices SET enabled = 0 WHERE account_id = ? AND (platform NOT IN ('windows','macos','android') OR id IN (SELECT device_id FROM portal_subscriptions WHERE account_id = ?))", (account_id, account_id))
                db.execute('DELETE FROM account_sessions WHERE account_id = ? AND device_id IN (SELECT id FROM devices WHERE enabled = 0)', (account_id,))
                self.core.next_auth_revision(db)
                self.audit(db, account_id, 'admin-subscriptions-revoked')
            return '订阅凭据已撤销。'
        raise Error('未知操作。')

    def admin_panel(self, csrf, account_id=None):
        esc = html.escape
        hidden = '<input type="hidden" name="csrf" value="' + esc(csrf, quote=True) + '">'
        def form(action, label, fields='', confirm=False):
            confirmation = ' onsubmit="return confirm(\'确认执行此操作？\')"' if confirm else ''
            return '<form action="/admin/portal/' + action + '" method="post"' + confirmation + '>' + hidden + fields + '<button type="submit">' + label + '</button></form>'
        if account_id is None:
            with self.db() as db:
                rows = db.execute('SELECT a.id, a.name, a.tag, a.enabled, a.password_set_at, e.email FROM accounts a LEFT JOIN portal_emails e ON e.account_id = a.id ORDER BY a.id DESC').fetchall()
                nodes = db.execute('SELECT n.id, n.display_name, g.why_text, g.specs FROM nodes n LEFT JOIN portal_node_guides g ON g.node_id = n.id ORDER BY n.priority').fetchall()
            content = '<section><h2>邮件与 Support</h2><p>发信：' + ('已配置（投递结果以服务商为准）' if self.mail_ready() else '未配置 SMTP') + ' · Support：' + esc(self.support) + '</p><p>Resend 收信：' + ('已配置，投递状态以服务商为准' if self.support_ready() else '未配置') + '。来信转发到指定邮箱，可在此以 Support 身份回复。</p>'
            with self.db() as db:
                inbox = db.execute('SELECT * FROM support_inbox ORDER BY received_at DESC LIMIT 50').fetchall()
            for item in inbox:
                status = '已回复' if item['replied_at'] else '转发已交给 Resend' if item['forwarded_at'] else '转发待重试'
                content += '<details id="support-' + esc(item['email_id'], quote=True) + '"><summary>' + esc(item['subject'] + ' · ' + item['sender']) + '</summary><p>' + esc(status + ' · 回复给：' + item['reply_to']) + '</p><p class="small">正文预览（最多 10,000 字）；完整邮件及附件见转发的 original.eml。</p><pre style="white-space:pre-wrap;overflow-wrap:anywhere">' + esc(item['body']) + '</pre>'
                if self.support_ready():
                    content += form('support-reply', '以 Support 身份回复', '<input type="hidden" name="email_id" value="' + esc(item['email_id'], quote=True) + '"><label>回复正文<textarea name="body" required maxlength="2000"></textarea></label>')
                content += '</details>'
            content += '</section>'
            content += '<section><h2>创建账号 / 替换旧账号</h2>' + form('create', '创建账号', '<label>新账号名<input name="name" required maxlength="32"></label><label>替换旧账号 ID（留空为新增）<input name="replace_id" type="number" min="1"></label>', True) + '</section>'
            content += '<section><h2>账号邮箱</h2><table><thead><tr><th>账号 / ID</th><th>邮箱</th><th>状态</th></tr></thead><tbody>'
            for row in rows:
                content += '<tr><td><a href="/admin/account/' + str(row['id']) + '">' + esc(row['name'] + '#' + row['tag']) + '</a> / ' + str(row['id']) + '</td><td>' + esc(row['email'] or '未验证') + '</td><td>' + ('已停用' if not row['enabled'] else '已设置密码' if row['password_set_at'] else '待认领') + '</td></tr>'
            content += '</tbody></table></section><section><h2>Portal 节点介绍</h2>'
            for row in nodes:
                content += '<details><summary>' + esc(row['display_name']) + '</summary>' + form('node-guide', '保存介绍', '<input type="hidden" name="node_id" value="' + esc(row['id'], quote=True) + '"><label>Why this<textarea name="why" maxlength="2000">' + esc(row['why_text'] or '') + '</textarea></label><label>Specs<textarea name="specs" maxlength="2000">' + esc(row['specs'] or '') + '</textarea></label>') + '</details>'
            return content + '</section>'
        with self.db() as db:
            bound = db.execute('SELECT email FROM portal_emails WHERE account_id = ?', (account_id,)).fetchone()
            pending = db.execute('SELECT email FROM portal_mail_tokens WHERE account_id = ? AND expires_at > ? ORDER BY created_at DESC LIMIT 1', (account_id, int(time.time()))).fetchone()
            events = db.execute('SELECT action, created_at FROM portal_audit WHERE account_id = ? ORDER BY id DESC LIMIT 15', (account_id,)).fetchall()
        fields = '<input type="hidden" name="account_id" value="' + str(account_id) + '">'
        content = '<section><h2>邮箱与登录</h2><p>已验证邮箱：' + esc(bound['email'] if bound else '无') + ' · 待验证：' + esc(pending['email'] if pending else '无') + '</p><div class="split">'
        for action, label in [('resend', '重发验证邮件'), ('reset', '发送密码重置邮件'), ('revoke-subscriptions', '撤销订阅凭据'), ('disable', '吊销整个账号')]:
            content += form(action, label, fields, action in ('disable', 'revoke-subscriptions'))
        content += '</div><p><a href="/admin/portal">创建替换账号 / 邮件设置</a></p><details><summary>账号操作记录</summary>'
        for row in events:
            content += '<p>' + esc(self.core.format_cn_time(row['created_at']) + ' · ' + row['action']) + '</p>'
        return content + '</details></section>'

    def respond(self, handler, status, data, cookie=None):
        body = json.dumps(data).encode()
        handler.send_response(status)
        for key, value in [('Content-Type', 'application/json'), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'), ('Referrer-Policy', 'no-referrer'), ('X-Content-Type-Options', 'nosniff')]:
            handler.send_header(key, value)
        if cookie is not None:
            handler.send_header('Set-Cookie', self.cookie(cookie))
        handler.end_headers()
        if handler.command != 'HEAD':
            handler.wfile.write(body)

    def handle(self, handler):
        target = urllib.parse.urlsplit(handler.path)
        if target.path not in ASSETS and not target.path.startswith('/portal-api/'):
            self.respond(handler, 404, {'error': 'Not found.'})
            return
        try:
            if target.query:
                raise Error('Invalid request.')
            if target.path == '/portal-api/resend':
                if handler.command != 'POST':
                    raise Error('Method not allowed.', 405)
                raw = handler.read_node_body(65536)
                headers = {name:handler.single_header(name) for name in ('svix-id', 'svix-timestamp', 'svix-signature')}
                self.respond(handler, 200, self.receive_support(raw, headers))
                return
            if not target.path.startswith('/portal-api/'):
                if handler.command not in ('GET', 'HEAD'):
                    raise Error('Method not allowed.', 405)
                filename, kind = ASSETS[target.path]
                with open(os.path.join(self.assets, filename), 'rb') as source:
                    body = source.read()
                handler.send_response(200)
                for key, value in [('Content-Type', kind), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'), ('Referrer-Policy', 'no-referrer'), ('X-Content-Type-Options', 'nosniff'), ('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")]:
                    handler.send_header(key, value)
                handler.end_headers()
                if handler.command != 'HEAD':
                    handler.wfile.write(body)
                return
            cookies = http.cookies.SimpleCookie()
            if handler.command == 'GET' and target.path == '/portal-api/documentation':
                self.respond(handler, 200, self.documentation())
                return
            cookies.load(handler.headers.get('Cookie', ''))
            token = cookies['__Host-sam_portal'].value if '__Host-sam_portal' in cookies else ''
            if handler.command == 'GET' and target.path == '/portal-api/profile':
                self.respond(handler, 200, self.profile(self.session(token), token))
                return
            if handler.command != 'POST':
                raise Error('Method not allowed.', 405)
            if handler.headers.get_all('Origin') != [self.origin]:
                raise Error('Request origin rejected.', 403)
            if len(handler.headers.get_all('Content-Length', [])) != 1 or handler.headers.get('Transfer-Encoding') or handler.headers.get('Content-Encoding'):
                raise Error('Invalid request framing.')
            data = handler.read_json()
            action = target.path.removeprefix('/portal-api/')
            fields = {'register': {'name', 'email'}, 'identify': {'identity'}, 'login': {'identity', 'password'}, 'claim': {'identity','email'},
                      'reset': {'identity'}, 'verify': {'token','password'}, 'verify-info': {'token'},
                      'logout': set(), 'email': {'email','password'}, 'subscription': set(), 'subscription/rotate': {'password'},
                      'devices/create': {'name'}, 'devices/show': {'device_id'}, 'devices/rotate': {'device_id','password'},
                      'devices/revoke': {'device_id'}, 'devices/rename': {'device_id','name'}}
            if action not in fields or set(data) != fields[action]:
                raise Error('Invalid request.')
            if action in ('register', 'identify', 'login', 'claim', 'reset', 'verify', 'verify-info'):
                self.limit('ip:' + handler.source_address(), maximum=30)
                if action in ('identify', 'login', 'claim', 'reset'):
                    self.limit('identity:' + str(data.get('identity', '')).strip().replace(' #', '#'), maximum=15)
                if action == 'register':
                    self.register(data['name'], data['email'])
                    self.respond(handler, 200, {'ok': True, 'message': 'Check your email to set your password and finish creating your account.'})
                elif action == 'identify':
                    row = self.identity(data.get('identity'))
                    self.respond(handler, 200, {'step': 'email' if row and row['password_hash'] is None else 'password'})
                elif action == 'login':
                    issued = self.login(data.get('identity'), data.get('password'))
                    self.respond(handler, 200, {'ok': True}, issued)
                elif action == 'verify-info':
                    candidate = data['token']
                    if not isinstance(candidate, str) or not self.core.TOKEN_RE.fullmatch(candidate):
                        raise Error('This link is invalid or expired.')
                    with self.db() as db:
                        record = db.execute('SELECT purpose FROM portal_mail_tokens WHERE token_hash = ? AND expires_at > ?', (self.core.secret_hash(candidate), int(time.time()))).fetchone()
                        if not record:
                            record = db.execute("SELECT 'register' AS purpose FROM portal_registrations WHERE token_hash = ? AND expires_at > ?", (self.core.secret_hash(candidate), int(time.time()))).fetchone()
                    if not record:
                        raise Error('This link is invalid or expired.')
                    self.respond(handler, 200, {'needs_password': record['purpose'] != 'email'})
                elif action == 'verify':
                    identity = self.finish_mail(data.get('token'), data.get('password'))
                    self.respond(handler, 200, {'ok': True, 'identity': identity}, '')
                else:
                    if not self.mail_ready():
                        raise Error('Email service is not configured. Contact support.', 503)
                    row = self.identity(data.get('identity'))
                    if action == 'claim':
                        email = email_address(data.get('email'))
                        if row and row['password_hash'] is None:
                            self.request_mail(row['id'], email, 'claim')
                    elif row:
                        with self.db() as db:
                            bound = db.execute('SELECT email FROM portal_emails WHERE account_id = ?', (row['id'],)).fetchone()
                        if bound:
                            self.request_mail(row['id'], bound['email'], 'reset')
                    self.respond(handler, 200, {'ok': True, 'message': 'If the account is eligible, a verification email has been sent.'})
                return
            account = self.session(token)
            if not hmac.compare_digest(handler.headers.get('X-CSRF-Token', ''), self.csrf(token)):
                raise Error('Refresh the page and try again.', 403)
            if action == 'logout':
                with self.db() as db:
                    db.execute('DELETE FROM portal_sessions WHERE token_hash = ?', (self.core.secret_hash(token),))
                self.respond(handler, 200, {'ok': True}, '')
            elif action in ('email', 'subscription/rotate', 'devices/rotate'):
                self.limit('sensitive:' + str(account['id']), maximum=15)
                verified = self.core.account_password_credentials(self.cfg['db'], account['name'], account['tag'], data.get('password'))
                if not verified or verified[1] != account['password_hash']:
                    raise Error('Incorrect password.', 403)
                if action == 'email':
                    self.request_mail(account['id'], data.get('email'), 'email', verified[1])
                    self.respond(handler, 200, {'ok': True})
                else:
                    self.respond(handler, 200, {'url': self.subscription(account['id'], True, verified[1], device_id=data.get('device_id'))})
            elif action == 'devices/create':
                self.limit('device-create:' + str(account['id']), maximum=32)
                self.respond(handler, 200, {'url': self.subscription(account['id'], expected_password=account['password_hash'], name=data['name'])})
            elif action == 'devices/show':
                self.respond(handler, 200, {'url': self.subscription(account['id'], expected_password=account['password_hash'], device_id=data['device_id'])})
            elif action in ('devices/revoke', 'devices/rename'):
                self.device_action(account['id'], data['device_id'], action.split('/')[1], data.get('name'), account['password_hash'])
                self.respond(handler, 200, {'ok': True})
            elif action == 'subscription':
                self.respond(handler, 200, {'url': self.subscription(account['id'], expected_password=account['password_hash'])})
            else:
                raise Error('Not found.', 404)
        except Error as error:
            self.respond(handler, error.status, {'error': str(error)})
        except (ValueError, self.core.ActivationError, http.cookies.CookieError):
            self.respond(handler, 400, {'error': 'Invalid request. Passwords must be 8–128 printable characters.'})
        except self.core.RequestReadAborted:
            return
        except Exception:
            self.respond(handler, 503, {'error': 'Service unavailable. Please try again later.'})
