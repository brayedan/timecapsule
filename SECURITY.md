# Security Model & Threat Boundaries

`hermes-timecapsule` is a local-only, stdlib-only Hermes Agent plugin. This document states what the plugin enforces, what it does **not** pretend to enforce, and how operators should deploy it.

## 1. Encryption at Rest (`hmac-sha256-ctr-etm-v1`)

All v2 capsules encrypt their message and attachments using a stdlib-only Encrypt-then-MAC AEAD construction (`crypto_seal.py`):

- **Key derivation**: HKDF-SHA256 splits a fresh per-capsule 256-bit Data Encryption Key (DEK) and 128-bit nonce into independent encryption and MAC subkeys.
- **Cipher & MAC**: HMAC-SHA256 in counter mode (`HMAC-SHA256-CTR`) with an Encrypt-then-MAC HMAC-SHA256 tag verified in constant time (`hmac.compare_digest`).
- **Associated Authenticated Data (AAD)**: Every capsule's ciphertext authenticates `{v, id, condition, sealed_at, sealed_by, seal_mode}` in canonical JSON. Modifying a capsule's `release_date`, `condition`, or `sealed_by` directly in `store.json` causes MAC verification to fail on decryption.

### Two Seal Tiers (Honest Boundaries)

| Mode | DEK Wrapper | Autonomous Date/Silence Open? | Protects Against Hostile Local Disk Reader? |
| --- | --- | --- | --- |
| `vault` (default) | 256-bit master key (`TIMECAPSULE_MASTER_KEY` or `0o600` `.timecapsule.key`) | Yes | **Partial**: keeps `store.json` free of plaintext and detects tampering, but an attacker who can read **both** `store.json` and the master key can decrypt early. |
| `passphrase` | `hashlib.scrypt` (`N=16384, r=8, p=1`; PBKDF2-SHA256 600k fallback) | Opens state machine, requires passphrase to decrypt | **Yes**: the passphrase is never stored on disk; ciphertext remains confidential even if both `store.json` and `.timecapsule.key` are compromised. |

No purely local program can guarantee cryptographic time-lock encryption without a trusted external witness or hardware enclave. If you require confidentiality against someone with full root access to the host before the release date, use `passphrase` mode and keep the passphrase off the host.

## 2. Information Disclosure & Oracle Prevention

- **Metadata-only while sealed**: `timecapsule_list`, `GET /capsules`, and `GET /capsules/{id}` never return message text or attachment bytes/filenames unless `status == "open"`.
- **Open-only search**: `timecapsule_search` and `GET /search` skip all `sealed`, `grace`, and `pending-deletion` capsules without decrypting them, eliminating content-search oracle leaks.
- **Passphrase transport**: Passphrases are accepted only in `POST` JSON bodies (`/seal`, `/capsules/{id}/open`, `/capsules/{id}/unlock`, `/export`, `/import`), never in URL query parameters.
- **Read-only inspection**: Viewing a capsule in the Desktop or Dashboard UI calls `inspect_capsule()`, which advances lazy state transitions without calling `_touch()`, so inspecting a vault never resets a `silence` countdown or releases a `manual` capsule.

## 3. Clock-Rollback Protection

Every store operation records a UTC high-water timestamp (`clock_high_water`). If the system clock moves backward by more than 5 minutes (`300s`):

1. The jump is appended to `clock_rollbacks` (capped at the last 10 events).
2. When `strict_clock_guard` is `true` (default), `clock_guard_active` is set to `true` and all time-gated transitions (`sealed → grace` and `grace → open`) are held.
3. **Human-only escape hatch**: Clearing the hold requires an explicit operator action — `/timecapsule ack-clock` or the **Acknowledge Rollback** button in the UI (`POST /api/plugins/timecapsule/clock/acknowledge`). The agent toolset intentionally exposes no tool to dismiss the clock guard autonomously.

## 4. Filesystem, Locking & Attachment Safety

- **Permissions**: Store directory is created `0o700`; `store.json`, `.timecapsule.key`, `.timecapsule.lock`, and `store.json.v1.bak` are written `0o600`.
- **Durability**: `_atomic_write` writes a `0o600` temp file, calls `fsync`, atomically replaces the target (with Windows retry), and `fsync`s the parent directory on POSIX.
- **Race-safe locking**: `_FileLock` uses exclusive `O_CREAT | O_EXCL` with a UUID ownership token. Stale locks (> 30s) are broken by re-verifying `(inode, mtime, token)` and atomically moving them aside with `os.replace`, preventing a contender from unlinking a freshly acquired lock.
- **Attachments**: Symlinks are rejected; local path attachments are checked against Hermes's public `agent.file_safety.get_read_block_error` when running inside Hermes; sizes are capped at 256 KiB per file / 512 KiB per capsule (5 files max).
- **Zero private Hermes imports**: Only documented public Hermes plugin APIs (`plugins.plugin_storage`, `hermes_cli.config`, `hermes_constants`, `agent.file_safety`) are imported, all with stdlib fallbacks.

## 5. Store control-plane integrity (F1)

Capsule bodies are AEAD-sealed, but status, release conditions, timestamps and `last_activity_at` live in `store.json`. `store_mac` (HMAC-SHA256 under a subkey of the master key) authenticates all of it; a mismatch refuses every operation. **Honest boundary:** with the default on-disk key file, someone who can read the disk can read the key and re-sign an edited store. Use a passphrase capsule or an off-disk `TIMECAPSULE_MASTER_KEY` when the disk itself is untrusted. Restoring an older valid store is not detected.
