# Changelog

All notable changes to `hermes-timecapsule` are documented in this file.

## [0.2.0] - 2026-12-18

### Security (F1)
- **Store control-plane integrity:** `store.json` now carries `store_mac` (HMAC-SHA256, subkey of the master key) over every field except itself. Editing status, conditions, timestamps or `last_activity_at` without the key fails closed ("store.json failed its integrity check"). Legacy unsigned stores load once and are signed on the next write. Limit: not effective against an attacker who can read the on-disk key file, nor against restoring an older valid store.

### Changed
- Structured refusals (`CapsuleError.details`) now include `seal_mode` alongside `status` (additive; reconciles the audit's 41/42 backward-compat note).

### Added
- **Authenticated encryption at rest (`crypto_seal.py`)**: Stdlib-only `hmac-sha256-ctr-etm-v1` AEAD (HKDF-SHA256 + HMAC-SHA256-CTR + Encrypt-then-MAC HMAC-SHA256) with AAD binding `{v, id, condition, sealed_at, sealed_by, seal_mode}` to detect metadata/release-date tampering.
- **Two seal modes**: `vault` (default, per-capsule DEK wrapped by 256-bit store master key from `TIMECAPSULE_MASTER_KEY` or `0o600` `.timecapsule.key`) and `passphrase` (`scrypt`-wrapped DEK; passphrase never stored).
- **Automatic v1 → v2 store migration**: Atomically upgrades v0.1.x plaintext stores on first write (or via `/timecapsule migrate`), saving a `0o600` backup (`store.json.v1.bak`).
- **Native Hermes Desktop & Webapp UI (`desktop/plugin.js`)**: Zero-build ESM plugin using `@hermes/plugin-sdk`, `react`, and `react/jsx-runtime`, with `ROUTES_AREA`, `SIDEBAR_NAV_AREA`, `PALETTE_AREA`, `STATUSBAR_AREAS.right`, theme variables (`var(--ui-*)`), visual Grace Ladder, progress timelines, and UTC-safe date selection.
- **Hard clock-rollback guard**: `strict_clock_guard` (default `true`) holds date/silence releases on backward clock jumps > 5 minutes until acknowledged by a human operator via `/timecapsule ack-clock` or `POST /clock/acknowledge`.
- **Operator `/timecapsule` slash command**: `status`, `list`, `ack-clock`, and `migrate`.
- **New agent tools**: `timecapsule_search` (open capsules only), `timecapsule_export` (SHA-256-checksummed JSON bundle), and `timecapsule_import` (validated import with fresh monotonic IDs).
- **Tags and encrypted attachments**: Up to 8 public tags and up to 5 encrypted attachments (256 KiB each, 512 KiB total) per capsule.

### Fixed
- **Split-brain `timecapsule_root`**: `dashboard/plugin_api.py` now reads `plugins.entries.timecapsule.settings` via `hermes_cli.config.load_config_readonly()`, matching the agent tools.
- **Local-time vs. UTC date bug**: Both `desktop/plugin.js` and `dashboard/dist/index.js` convert `datetime-local` inputs to UTC ISO 8601 (`toISOString()`) before calling `/seal`.
- **Invalid dashboard icon**: Changed `dashboard/manifest.json` icon from `"Hourglass"` (unmapped) to `"Clock"`.
- **Missing `homepage`**: Added `homepage: https://github.com/brayedan/timecapsule` to `plugin.yaml` and raised `requires_hermes` to `">=0.23.4"`.
- **Clock comparison**: `_clock_watch` now compares UTC `datetime` objects instead of lexicographical ISO strings, and `_now()` normalizes injected `now_fn` values to UTC.
- **Stale-lock unlink race**: `_FileLock._try_break_stale()` now verifies `(inode, mtime, token)` and moves stale locks aside with `os.replace`.
- **POSIX durability & directory permissions**: `_atomic_write` now `fsync`s the parent directory on POSIX; store root is created with `0o700`.
- **Removed stray non-public context**: Scrubbed all unrelated draft references from engine comments, security notes, and legacy UI code.

## [0.1.1] - 2026-04-20

- Cap-check refresh ordering, token-checked `_FileLock`, `_atomic_write` with `fsync` and Windows retry, row shape validation, strict `_int_arg`, fractional-second ISO date normalization, structured refusal `details`, richer deletion announcements, and warn-and-record clock rollback detection.

## [0.1.0] - 2026-04-19

- Initial release: `date`, `silence`, and `manual` release conditions, grace ladder, slow announced deletion, 7 Hermes tools, and web dashboard tab.
