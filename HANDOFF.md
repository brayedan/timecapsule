# HANDOFF — hermes-timecapsule 0.2.0 (candidate)

## State
- v0.2.0: authenticated encryption at rest (`hmac-sha256-ctr-etm-v1`, stdlib only; vault and passphrase tiers), v1→v2 store migration with backup, strict clock-rollback guard with an acknowledge escape hatch, encrypted attachments, open-only search, SHA-256 export/import, desktop surface. Source of the code: the 2026-12-18 Gemini return, independently audited (Gate 12).
- **F1 fixed in this candidate:** `store.json`'s control plane (status, conditions, timestamps, `last_activity_at`, clock high-water) is covered by `store_mac`, an HMAC-SHA256 keyed from the master key; an edit made without the key fails closed. Harness: `tests/test_f1_store_integrity.py` (4 of its 7 tests fail on the unpatched 0.2.0, all pass patched).
- Bug 9 fixed: estate-free `demo-script.md` + deterministic `demo/run_demo.py`. §3.2 reconciled: structured refusals carry `seal_mode`; documented in CHANGELOG.

## Known limitations
- **Vault tier and the on-disk key:** with the default key file (`.timecapsule.key` beside the store) an attacker who can read the disk can read the key, recompute `store_mac` and edit anything. `store_mac` defeats edits made without the key (synced/shared store, wrong key, accidents). For a hard guarantee use a passphrase capsule, or supply `TIMECAPSULE_MASTER_KEY` from outside the disk.
- **Rollback:** restoring an older, valid store+mac pair is not detected.
- **Legacy stores:** an unsigned store is accepted once and signed on its next write (`status` shows `store_integrity: unsigned-legacy` until then).
- Time-based release trusts the host clock (rollback guard exists; it is not a trusted time source).

## How to verify
```
python -m unittest discover -s tests        # incl. tests/test_f1_store_integrity.py
python demo/run_demo.py
```
See VERIFICATION.md for the recorded run.

## Next steps
1. The maintainer re-runs the audit's own F1 harness against this tree (this repo's harness is Grok's re-creation of the failure shape, not the audit's).
2. Decide whether to document the on-disk-key limit more prominently in README.
3. Owner eyes-on; any push, PR or catalog SHA bump stays the owner's personal call.
