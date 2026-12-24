---
name: timecapsule
description: Seal messages and small attachments encrypted at rest until a date, N days of silence, or manual release, with a grace ladder and slow, announced deletion.
---

# Time Capsule

Use the `timecapsule_*` tools when the user wants to seal a message (or small file attachments) for a future date, after N days of silence (dead-man's switch), or for manual release later.

## Core Rules

1. **Respect the seal**: Never attempt to read `store.json` directly or bypass the engine. Sealed, grace, and pending-deletion capsules expose metadata only (`id`, `label`, `tags`, `condition`, `status`, timestamps).
2. **Choose the right seal mode**:
   - **Vault mode (default, omit `passphrase`)**: Encrypts payloads under the store master key so date and silence capsules can open autonomously without the sealer present.
   - **Passphrase mode (supply `passphrase`)**: Encrypts payloads under a `scrypt`-derived key that is never stored on disk. Warn the user that losing the passphrase makes the capsule unrecoverable, and never log or repeat the passphrase back unnecessarily.
3. **Explain the grace ladder**: When a release condition is met (or a manual capsule is released by its sealer), the capsule enters `grace` for `grace_days` (default 3) before becoming `open`. During grace, the original sealer can call `timecapsule_reseal`.
4. **Slow, announced deletion**: `timecapsule_delete` starts a countdown (`delete_days`, default 7). The capsule can be rescued with `timecapsule_restore` until the countdown expires, after which its ciphertext is purged and a permanent record is appended to the deletion ledger.
5. **Open-only search and export**: `timecapsule_search` and `timecapsule_export` operate strictly on `open` capsules. Sealed capsules are never decrypted or searched.
6. **Clock-rollback guard**: If `timecapsule_status` reports `clock.guard_active: true`, date and silence releases are held for safety. Tell the user to verify the system clock and run `/timecapsule ack-clock` (or click **Acknowledge Rollback** in the Desktop UI) to resume releases.

## Tool Summary

- `timecapsule_seal`: Seal a message (with optional `label`, `tags`, `passphrase`, `attachments`) under `date`, `silence`, or `manual`.
- `timecapsule_list`: List capsule metadata (filter by `status`, `tag`, or metadata `query`).
- `timecapsule_open`: Open an `open` capsule (or release a `manual` capsule into grace). Pass `passphrase` for passphrase-mode capsules.
- `timecapsule_reseal`: Pull a capsule in `grace` back to `sealed` (sealer only).
- `timecapsule_delete` / `timecapsule_restore`: Start or cancel an announced deletion countdown.
- `timecapsule_status`: Inspect store version, cipher, counts, clock guard, and deletion ledger.
- `timecapsule_search`: Full-text search across `open` capsules only.
- `timecapsule_export` / `timecapsule_import`: Export or import SHA-256-checksummed bundles of `open` capsules.
