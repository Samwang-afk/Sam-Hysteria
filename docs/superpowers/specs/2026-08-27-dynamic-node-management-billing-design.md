# Dynamic Node Management and Versioned Billing Design

Date: 2026-08-27  
Status: Awaiting written-spec approval

## Goal

Allow an operator to change a node's future traffic multiplier, edit its public
name and line description, and manage an already provisioned node's lifecycle
from the existing admin page. A multiplier change must never re-rate stored
usage or misprice a delayed traffic event. The first production change sets the
Malaysia line to `4.3x` usage and keeps its visible theme purple.

## Selected approach

Use an append-only rate schedule keyed by node and effective time. Keep the
existing `gold` wire token as the backwards-compatible name for the purple
theme. Keep SSH, root access, and node-key provisioning in the existing shell
and CLI workflow; the web admin manages only nodes already registered with the
central service.

This is preferred over either changing the current locked row in place, which
would misprice events that may arrive up to 90 days late, or renaming the wire
token to `purple`, which would make Android 0.2.3 reject the node directory and
make Windows 0.2.3 fall back to blue.

## Billing data model

Add one table:

```sql
CREATE TABLE node_usage_rates (
  node_id TEXT NOT NULL REFERENCES nodes(id),
  effective_at INTEGER NOT NULL CHECK (effective_at >= 0),
  multiplier_tenths INTEGER NOT NULL
    CHECK (multiplier_tenths BETWEEN 1 AND 1000),
  created_at INTEGER NOT NULL,
  first_applied_at INTEGER,
  cancelled_at INTEGER,
  PRIMARY KEY (node_id, effective_at)
);
```

Migration is idempotent. For each existing node with a configured effective
time, seed its current multiplier at that time and copy the old
`usage_multiplier_locked_at` value to `first_applied_at`. A pre-existing row
with the same key but a different multiplier makes migration fail. Extend the
migration validator to verify the new table, bounds, unique key, legacy seed,
and first-applied state. Preserve the old
`usage_multiplier_tenths`, `usage_multiplier_effective_at`, and
`usage_multiplier_locked_at` columns as deprecated migration input, but stop
using them as the billing authority. They do not make an older backend safe to
run after a new schedule activates.

For every signed traffic event, select the newest non-cancelled schedule row
whose `effective_at <= sampled_at`. If none exists, use `1.0x`. Continue writing
the already calculated charge to `usage_monthly.charged_decibytes`; historical
monthly totals are never recalculated. Set `first_applied_at` once when an event
first uses a schedule row, including an empty traffic sample, so the admin can
audit whether a planned rate is live.

`node-rate-add` accepts a multiplier and a UTC+8 effective time at least 300
seconds after the server's current time. It reads server time and validates and
inserts in one `BEGIN IMMEDIATE` transaction. It rejects duplicate effective
times, invalid node IDs, disabled nodes, a new entry that does not come after
the latest schedule, or a node that is still default, selectable, or not drain
ready. Each node may have only one non-cancelled future schedule.

There is no rate edit or delete operation. `node-rate-cancel` may set
`cancelled_at` only while the schedule is unapplied, the node remains closed
and drain ready, and its effective time is still at least 300 seconds away.
Multiplier, effective time, and creation time never change; application and
cancellation timestamps are the only mutable audit fields.

## Public node metadata

`line_description` stores only the base route description, such as
`CN2 GIA 高速跨国专线`. The directory returns the canonical
`usage_multiplier_tenths` separately and also composes the public description
as `CN2 GIA 高速跨国专线 · 4.3× 用量` whenever the active multiplier is not
`1.0x`. Android and Windows display that server string directly. This keeps the
text synchronized with billing and makes 0.2.3 disclose `4.3×` even before it is
updated.

At directory request time, the backend returns the currently effective
multiplier. A scheduled future rate appears in the admin as “next rate” but is
not shown to clients until its effective time.

The generic database migration does not rewrite free-form descriptions. During
the production cutover, an idempotent guarded action changes Malaysia's exact
legacy text `CN2 GIA 高速跨国专线 · 2.2× 用量` to the base text
`CN2 GIA 高速跨国专线`. It succeeds if the base text is already present and
fails on any other value, preventing a duplicate old/new multiplier suffix.

The supported wire tokens remain `gold`, `blue`, and `orange`. Admin labels
`gold` as “紫色（兼容）”; Android and Windows continue rendering it with the
existing purple palette. Premium-line styling and the lightning icon depend on
`accent_token == "gold"`, not on a particular multiplier value.

## Admin controls

Extend the existing node table instead of adding a new page.

Each registered node has:

- editable display name, base line description, and labeled theme selector;
- current rate, next scheduled rate, effective time, and first-applied state;
- a native `datetime-local` input and multiplier input for appending one future
  schedule entry;
- an auditable cancel action while the single future schedule is still safely
  cancellable;
- existing open/close control;
- “set default” when the node is selectable and passes the existing availability
  gates;
- “disable” only after it is not default, is closed, and the existing drain
  readiness check passes.

All POST actions reuse the current admin session, exact-Origin validation, CSRF
token, bounded form parsing, transaction boundaries, audit log, and flash
message pattern. The page never accepts SSH passwords, root commands, or raw
node keys. New hardware is provisioned with the existing installer and
`node-register`; once registered, it appears in the admin automatically in a
closed staging state.

“Set default” uses a dedicated atomic operation. Inside one
`BEGIN IMMEDIATE` transaction it reloads current Agent, Auth, cache, stats,
heartbeat, and probe state, runs the shared availability policy using current
server time, and only then switches the unique active node. It does not reuse a
stale page result or the existing configuration update path.

## Client behavior and release

Android and Windows fetch the directory whenever the selector opens, so newly
registered nodes, edited descriptions, lifecycle state, and effective rates do
not require hard-coded client entries. Their bundled offline/demo Malaysia row
is updated to `4.3x` and purple for consistency.

Release both clients as `0.2.4`. Publish the existing update-notice manifest as
`release.json` only after the APK and Windows installer, SHA sidecars, and full
and Range downloads are verified. Keep the minimum-version gate off: 0.2.3 can
still connect and sees the server-composed `4.3×` disclosure and purple line
stripe, while 0.2.4 also receives the corrected full purple premium styling and
lightning icon.

The first dynamic rate cutover is deliberately drain-first rather than
zero-downtime. Move the default away from Malaysia, close it, wait for the
existing drain gate, schedule `4.3x`, wait until an empty signed traffic event
marks the new row applied, then reopen it. This prevents any connected 0.2.3 or
0.2.4 client from crossing the price boundary with a cached old display. A
future zero-downtime design would require publishing next-rate metadata and a
client boundary refresh; it is outside this release.

## Failure handling

- A rejected rate or metadata change leaves the node and schedule unchanged.
- A delayed or replayed signed event uses its `sampled_at`; the existing event
  idempotency key still prevents double charging.
- A rate cannot be scheduled while the node is default, selectable, or not
  drained, and cannot start less than five minutes after the server accepts it.
- A node cannot become default or selectable until the current Agent, Auth
  revision, cache, stats, heartbeat, and probe gates pass.
- Closing a node blocks new selection but does not stop signed telemetry or an
  existing connection. Disabling remains gated on drain readiness.
- If deployment verification fails, keep the three production nodes and the
  public 0.2.3 downloads unchanged; do not activate the new schedule.
- Before a new row is first applied, rollback may restore the pre-migration
  backup. Once it is applied, binary downgrade is forbidden: recovery is a
  forward fix or a full restore of the pre-activation database, with explicit
  acknowledgement that later control-plane data would be lost.

## Verification

Backend self-test must prove:

1. migration seeds the old Malaysia `2.2x` boundary exactly once;
2. events before, at, and after multiple effective times charge `1.0x`, `2.2x`,
   then `4.3x` according to `sampled_at`;
3. a delayed pre-change event and an identical replay do not receive the new
   rate or add a second charge;
4. migration fails on a conflicting seeded rate and copies the old lock time to
   `first_applied_at`;
5. admin add/cancel rate, metadata, default, selectable, and disable actions
   enforce auth, CSRF, Origin, validation, the five-minute safety window,
   single-future-rate rule, health, and drain gates;
6. the directory reports the current rate and composed description, never a future
   rate or server secret.

Android and Windows checks must prove a `gold + 43` node shows the purple theme,
lightning icon, and `4.3× 用量`, while blue and orange nodes remain unchanged.

Production acceptance uses a disposable account and records raw and charged
usage for Hong Kong, Japan, and Malaysia with source `node_id`. It must verify
the exact multiplier arithmetic, a delayed boundary sample, replay
idempotency, admin totals, client profile totals, current connections, domain
provenance, node health, update manifest, artifact hashes, and Range downloads.
It also proves Malaysia was closed and drained across the boundary and that the
guarded base-description normalization is idempotent.
The disposable account is then disabled, propagated to all nodes, proven unable
to authenticate, and deleted before the release branch and `clients-v0.2.4`
tag are pushed.

## Delivery batches

1. Versioned rate table, migration, lookup, CLI, and billing tests.
2. Admin metadata, rate, default, drain, and disable controls.
3. Android and Windows `4.3x` rendering, purple premium predicate, artifacts,
   and update manifest.
4. Central migration, future Malaysia `4.3x` schedule, full production
   acceptance, independent audit, branch push, and release tag.
