# hermes-timecapsule

Cryptographically sealed messages for later — a local-first [Hermes Agent](https://hermesagent.com) plugin.

Seal notes and small file attachments encrypted at rest until a release condition is met:

- **Date** (`date`): opens after a UTC ISO 8601 timestamp.
- **Silence** (`silence`): opens after *N* days (1–365) with no mutating activity on the store (dead-man's switch).
- **Manual** (`manual`): opens only when the original sealer explicitly releases it.

Every capsule follows a **grace ladder** (`sealed → grace → open`) so the sealer can re-seal an accidental or premature trigger before the payload becomes readable, and **slow, announced deletion** (`pending-deletion → purged + permanent deletion ledger entry`) so nothing vanishes silently.

Zero external Python dependencies (stdlib only). Zero network calls. Local-only.

## What's in v0.2.0

- **Authenticated Encryption at Rest (`hmac-sha256-ctr-etm-v1`)**: Stdlib-only Encrypt-then-MAC AEAD with HKDF-SHA256 key derivation, per-capsule 256-bit DEKs, and AAD binding `{id, condition, sealed_at, sealed_by, seal_mode}` so tampering with a capsule's release date fails authentication.
- **Two Honest Seal Modes**:
  - `vault` (default): per-capsule DEK wrapped by a 256-bit store master key (`TIMECAPSULE_MASTER_KEY` or `0o600` `.timecapsule.key`). Zero plaintext in `store.json` while keeping autonomous date/silence opening possible.
  - `passphrase`: per-capsule DEK wrapped by `hashlib.scrypt` (PBKDF2-SHA256 fallback). The passphrase is never stored; protects confidentiality even against a local reader with access to both `store.json` and `.timecapsule.key`.
- **Automatic v1 → v2 Migration**: Existing v0.1.x plaintext stores upgrade atomically on first write (or via `/timecapsule migrate`), keeping a `0o600` backup (`store.json.v1.bak`).
- **Native Hermes Desktop & Webapp UI (`desktop/plugin.js`)**: Unified package shipping a zero-build ESM Desktop plugin alongside the shared FastAPI backend (`dashboard/plugin_api.py`) and legacy `dashboard/dist/` tab.
- **Hard Clock-Rollback Guard**: Backward system clock jumps > 5 minutes hold time-gated releases until a human operator acknowledges the rollback via `/timecapsule ack-clock` or the Desktop UI banner.
- **Tags, Encrypted Attachments, Open-Only Search, and Checksummed Export/Import**: Up to 8 public tags, up to 5 encrypted attachments (256 KiB each, 512 KiB total), search restricted strictly to `open` capsules, and SHA-256-verified JSON bundle export/import.

## Installation

```bash
hermes plugins install https://github.com/brayedan/timecapsule
```

Enable the plugin in `~/.hermes/config.yaml`:

```yaml
plugins:
  enabled:
    - timecapsule
  entries:
    timecapsule:
      settings:
        timecapsule_root: ""        # optional custom store directory
        strict_clock_guard: true    # hold time-gated releases on clock rollback
```

Optional: supply a 64-character hex 256-bit master key via `TIMECAPSULE_MASTER_KEY` (or the `master_key` secret setting in `config.yaml`) instead of an auto-generated `.timecapsule.key` file.

## Tools

| Tool | Purpose |
| --- | --- |
| `timecapsule_seal` | Seal a message (and optional tags, passphrase, attachments) under `date`, `silence`, or `manual`. |
| `timecapsule_list` | List capsule metadata (never content). Filter by `status`, `tag`, or metadata `query`. |
| `timecapsule_open` | Open an `open` capsule or release a `manual` capsule into grace. |
| `timecapsule_reseal` | Pull a capsule in `grace` back to `sealed` (sealer only). |
| `timecapsule_delete` | Start a slow, announced deletion countdown (`1..30` days). |
| `timecapsule_restore` | Cancel a pending deletion and return the capsule to `sealed`. |
| `timecapsule_status` | Show store version, cipher, counts, clock guard state, and deletion ledger. |
| `timecapsule_search` | Full-text search across `open` capsules only (zero search-oracle leak). |
| `timecapsule_export` | Export one or all `open` capsules as a SHA-256-checksummed JSON bundle. |
| `timecapsule_import` | Import a validated export bundle with fresh monotonic IDs. |

## Slash Command

```text
/timecapsule status
/timecapsule list [sealed|grace|open|pending-deletion]
/timecapsule ack-clock
/timecapsule migrate
```

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT

## Demo

`python demo/run_demo.py` replays the four demo beats (seal, early-open refused, release, announced deletion) deterministically with an injected clock — no network, no model. The recording script is `demo-script.md`.
