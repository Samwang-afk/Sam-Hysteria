# Account registration and Android recovery

## Scope

- Extend the existing activation flow so a new account is created atomically from an activation code, account name, user-selected four-character tag, and password.
- Make that registration flow visible in the Android, Windows, and macOS clients while keeping account/password login for existing users.
- Add an administrator action that prepares a legacy account for re-registration without deleting its quota or audit history.
- Recover the Android VPN service once after an unexpected Core exit and leave the UI in a usable stopped state if recovery fails.

## Backend

`POST /v1/activate` remains the single registration endpoint. New clients send `tag` and `password`; legacy requests without those fields retain their current behavior. New registration validates the requested tag, hashes the password, creates the account/device/session, and consumes the activation code in one database transaction.

The administrator cleanup action revokes devices and sessions, clears the password, and creates a one-time activation code bound to the retained account. Usage, quota, expiry, domain observations, and the account identity remain intact. The bound code can only restore that same account and tag.

## Clients

Unauthenticated clients show two explicit choices: **创建账号** and **已有账号登录**. Registration collects activation code, account name, four-character tag, and an eight-character-or-longer password. Successful registration stores the returned account session exactly like an ordinary login.

Windows and macOS continue sharing the same frontend and Rust command implementation. Android uses its existing activation storage path.

## Android recovery

The foreground VPN service becomes restartable by Android. An unexpected Core stop first changes the runtime state to reconnecting, then retries the current validated profile once. If that attempt fails, the service closes all Core resources and publishes a stopped state so the UI remains interactive. User-requested disconnects never trigger recovery.

## Verification

- Backend self-tests cover custom-tag registration, tag collisions, atomic failure, legacy compatibility, cleanup, retained audit data, and bound-code re-registration.
- Client tests/builds cover registration payloads and Android recovery decisions.
- Release builds must complete for Android and the shared Windows/macOS client before publishing.
