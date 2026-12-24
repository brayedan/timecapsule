"""hermes-timecapsule — cryptographically sealed messages for later (v0.2.0).

Stdlib only. One encrypted JSON store, atomic writes with POSIX directory
fsync, cross-process locking with race-safe stale-break, and authenticated
encryption at rest.

    <root>/store.json          — version 2 store: encrypted capsules[] + deletions[]
    <root>/.timecapsule.key    — 256-bit vault master key (0o600, unless env-supplied)
    <root>/.timecapsule.lock   — cross-process lockfile (0o600)

Statuses:
    sealed -> grace -> open
    sealed | grace | open -> pending-deletion -> (countdown expires) ->
        removed + permanent entry in deletions[]

Cryptographic seal (two tiers):
    vault      — default. Per-capsule 256-bit DEK wrapped by the store master
                 key (.timecapsule.key or TIMECAPSULE_MASTER_KEY). Keeps
                 store.json free of plaintext and binds release metadata into
                 the AEAD AAD so tampering with release dates fails MAC checks.
                 Allows autonomous date/silence opening without the sealer.
                 Honest limit: a local attacker who can read BOTH store.json
                 and the master key can decrypt vault capsules early.
    passphrase — user-supplied passphrase stretched with scrypt (or PBKDF2
                 fallback). The passphrase is never stored. Protects message
                 and attachment confidentiality even against a hostile disk
                 reader with access to store.json and .timecapsule.key.

Release conditions:
    date    — open after a date/time (UTC, ISO 8601).
    silence — open after N days with no mutating activity on the store.
    manual  — only the sealer can release it, by calling open explicitly.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from .crypto_seal import (
        ALG_ID,
        SEAL_MODES,
        CryptoError,
        load_or_create_master_key,
        seal_payload,
        unseal_payload,
    )
except ImportError:
    from crypto_seal import (  # type: ignore[no-redef]
        ALG_ID,
        SEAL_MODES,
        CryptoError,
        load_or_create_master_key,
        seal_payload,
        unseal_payload,
    )

STORE_VERSION = 2
EXPORT_FORMAT = "hermes-timecapsule-export-v1"

MESSAGE_MAX = 20_000
LABEL_MAX = 100
MAX_CAPSULES = 100
GRACE_DAYS_MAX = 30
DELETE_DAYS_MIN = 1
DELETE_DAYS_MAX = 30
SILENCE_DAYS_MIN = 1
SILENCE_DAYS_MAX = 365
TAGS_MAX = 8
TAG_LEN_MAX = 32
ATTACHMENTS_MAX = 5
ATTACHMENT_MAX_BYTES = 256 * 1024       # 256 KiB raw per file
ATTACHMENTS_TOTAL_MAX_BYTES = 512 * 1024  # 512 KiB raw per capsule
PASSPHRASE_MAX = 512

LOCK_TIMEOUT_S = 10
LOCK_STALE_S = 30
CLOCK_ROLLBACK_TOLERANCE_S = 300        # 5 minutes
CLOCK_ROLLBACK_LOG_MAX = 10

CONDITION_TYPES = ("date", "silence", "manual")
STATUSES = ("sealed", "grace", "open", "pending-deletion")

_ID_RE = re.compile(r"cap-\d{4,}")
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CapsuleError(Exception):
    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.details = details or {}


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_dt(value: str) -> datetime:
    """Parse an ISO 8601 date or datetime into an aware UTC datetime."""
    if not isinstance(value, str) or not value.strip():
        raise CapsuleError("release date must be an ISO 8601 date or datetime")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    text = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), text, count=1)
    try:
        dt = datetime.fromisoformat(text)
    except (ValueError, OverflowError):
        raise CapsuleError(f"unparseable date: {value!r} (use ISO 8601, e.g. 2026-12-31T15:00:00Z)")
    return _ensure_utc(dt)


def _dt(dt: datetime) -> str:
    return _ensure_utc(dt).isoformat(timespec="seconds")


def _int_arg(name: str, value, lo: int, hi: int) -> int:
    """Strict integer coercion for tool arguments."""
    if isinstance(value, bool):
        raise CapsuleError(f"{name} must be an integer, not a boolean")
    if isinstance(value, float) and not value.is_integer():
        raise CapsuleError(f"{name} must be an integer, got {value!r}")
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        raise CapsuleError(f"{name} must be an integer, got {value!r}")
    if not lo <= n <= hi:
        raise CapsuleError(f"{name} must be {lo}..{hi}, got {n}")
    return n


def _normalize_tags(tags) -> list[str]:
    if tags is None:
        return []
    if not isinstance(tags, list):
        raise CapsuleError("tags must be a list of strings")
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        if not isinstance(raw, str):
            raise CapsuleError("each tag must be a string")
        cleaned = raw.strip().lower()
        if not cleaned:
            continue
        if len(cleaned) > TAG_LEN_MAX or not _TAG_RE.fullmatch(cleaned):
            raise CapsuleError(
                f"invalid tag {raw!r}: use 1..{TAG_LEN_MAX} lowercase letters, digits, '-' or '_'"
            )
        if cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    if len(out) > TAGS_MAX:
        raise CapsuleError(f"at most {TAGS_MAX} tags per capsule")
    return out


def _sanitize_filename(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise CapsuleError("attachment filename is required")
    base = Path(name.strip()).name
    if not base or base in (".", "..") or "/" in base or "\\" in base or "\x00" in base:
        raise CapsuleError(f"invalid attachment filename: {name!r}")
    if len(base) > 120:
        raise CapsuleError(f"attachment filename exceeds 120 characters: {base!r}")
    return base


def _prepare_attachments(attachments) -> list[dict]:
    """Validate and normalize attachments into encrypted-payload entries.

    Each input entry may specify either:
      - ``{"filename": "...", "content_b64": "...", "mime_type": "..."}``
      - ``{"path": "/abs/path/to/file"}`` (checked against Hermes file_safety if available)
    """
    if not attachments:
        return []
    if not isinstance(attachments, list):
        raise CapsuleError("attachments must be a list")
    if len(attachments) > ATTACHMENTS_MAX:
        raise CapsuleError(f"at most {ATTACHMENTS_MAX} attachments per capsule")

    prepared: list[dict] = []
    total_bytes = 0
    for item in attachments:
        if not isinstance(item, dict):
            raise CapsuleError("each attachment must be an object")
        if "path" in item and item["path"]:
            raw_path = str(item["path"])
            try:
                from agent.file_safety import get_read_block_error  # public Hermes API
                err = get_read_block_error(os.path.abspath(raw_path))
                if err:
                    raise CapsuleError(f"attachment blocked by file safety policy: {err}")
            except ImportError:
                pass
            p = Path(raw_path)
            if p.is_symlink():
                raise CapsuleError(f"refusing symlink attachment: {raw_path}")
            if not p.is_file():
                raise CapsuleError(f"attachment path is not a regular file: {raw_path}")
            size = p.stat().st_size
            if size > ATTACHMENT_MAX_BYTES:
                raise CapsuleError(
                    f"attachment {p.name!r} exceeds {ATTACHMENT_MAX_BYTES // 1024} KiB limit"
                )
            raw_bytes = p.read_bytes()
            filename = _sanitize_filename(item.get("filename") or p.name)
            mime_type = (
                str(item.get("mime_type") or "").strip()
                or mimetypes.guess_type(filename)[0]
                or "application/octet-stream"
            )
        else:
            filename = _sanitize_filename(item.get("filename") or "")
            b64 = item.get("content_b64")
            if not isinstance(b64, str) or not b64:
                raise CapsuleError(f"attachment {filename!r} requires content_b64 or path")
            try:
                raw_bytes = base64.b64decode(b64.encode("ascii"), validate=True)
            except Exception:
                raise CapsuleError(f"attachment {filename!r} has invalid base64 content")
            if len(raw_bytes) > ATTACHMENT_MAX_BYTES:
                raise CapsuleError(
                    f"attachment {filename!r} exceeds {ATTACHMENT_MAX_BYTES // 1024} KiB limit"
                )
            mime_type = (
                str(item.get("mime_type") or "").strip()
                or mimetypes.guess_type(filename)[0]
                or "application/octet-stream"
            )

        total_bytes += len(raw_bytes)
        if total_bytes > ATTACHMENTS_TOTAL_MAX_BYTES:
            raise CapsuleError(
                f"total attachment size exceeds {ATTACHMENTS_TOTAL_MAX_BYTES // 1024} KiB per capsule"
            )
        prepared.append({
            "filename": filename,
            "mime_type": mime_type[:100],
            "size_bytes": len(raw_bytes),
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "content_b64": base64.b64encode(raw_bytes).decode("ascii"),
        })
    return prepared


class _FileLock:
    """Cross-process lock via exclusive lockfile creation with race-safe stale-break."""

    def __init__(self, root: Path):
        self._path = Path(root) / ".timecapsule.lock"
        self._token = ""

    def _try_break_stale(self) -> None:
        """Break a stale lockfile without unlinking a fresh contender's lock."""
        try:
            st = self._path.stat()
        except FileNotFoundError:
            return
        if time.time() - st.st_mtime <= LOCK_STALE_S:
            return
        try:
            stale_token = self._path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError):
            return
        # Re-check stat + move-aside atomically so two contenders cannot both
        # unlink a newly acquired lock created in between.
        trash = self._path.with_name(f".timecapsule.lock.stale.{uuid.uuid4().hex[:8]}")
        try:
            st2 = self._path.stat()
            if st2.st_ino != st.st_ino or st2.st_mtime != st.st_mtime:
                return
            if self._path.read_text(encoding="utf-8") != stale_token:
                return
            os.replace(self._path, trash)
        except (FileNotFoundError, PermissionError, OSError):
            return
        finally:
            try:
                trash.unlink()
            except OSError:
                pass

    def __enter__(self):
        self._token = uuid.uuid4().hex
        deadline = time.time() + LOCK_TIMEOUT_S
        while True:
            try:
                fd = os.open(str(self._path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.write(fd, self._token.encode("ascii"))
                os.close(fd)
                return self
            except (FileExistsError, PermissionError):
                try:
                    age = time.time() - self._path.stat().st_mtime
                except FileNotFoundError:
                    if time.time() > deadline:
                        raise CapsuleError(
                            "timecapsule store could not be locked "
                            "(permission denied creating the lockfile?)"
                        )
                    time.sleep(0.05)
                    continue
                if age > LOCK_STALE_S:
                    self._try_break_stale()
                    continue
                if time.time() > deadline:
                    raise CapsuleError("timecapsule store is locked by another writer")
                time.sleep(0.05)

    def __exit__(self, *exc):
        try:
            contents = self._path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError):
            return False
        if contents == self._token:
            try:
                self._path.unlink()
            except FileNotFoundError:
                pass
        return False


def _fsync_dir(directory: Path) -> None:
    """Best-effort POSIX directory fsync so atomic renames survive power loss."""
    if os.name == "nt":
        return
    try:
        dfd = os.open(str(directory), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _atomic_write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        last_exc = None
        for _ in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError as exc:
                last_exc = exc
                time.sleep(0.05)
        else:
            if last_exc is None:  # pragma: no cover
                raise RuntimeError("atomic write failed without an exception")
            raise last_exc
        _fsync_dir(path.parent)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _check_id(capsule_id) -> str:
    if not _ID_RE.fullmatch(str(capsule_id or "")):
        raise CapsuleError(f"invalid capsule id: {capsule_id!r} (expected cap-NNNN)")
    return str(capsule_id)


def _public(capsule: dict) -> dict:
    """Metadata only — NEVER message content or attachment bytes/filenames."""
    return {
        "id": capsule["id"],
        "label": capsule.get("label", ""),
        "tags": list(capsule.get("tags") or []),
        "sealed_by": capsule.get("sealed_by", ""),
        "sealed_at": capsule.get("sealed_at", ""),
        "condition": capsule["condition"],
        "grace_days": capsule.get("grace_days", 3),
        "delete_days": capsule.get("delete_days", 7),
        "status": capsule["status"],
        "seal_mode": capsule.get("seal_mode", "legacy-plaintext" if "message" in capsule else "vault"),
        "attachment_count": int(capsule.get("attachment_count", 0)),
        "grace_started_at": capsule.get("grace_started_at"),
        "grace_ends_at": capsule.get("grace_ends_at"),
        "pending_deletion_at": capsule.get("pending_deletion_at"),
        "delete_after": capsule.get("delete_after"),
        "opened_at": capsule.get("opened_at"),
    }


def _bundle_checksum(capsules: list[dict]) -> str:
    canonical = json.dumps(capsules, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class TimeCapsule:
    """One encrypted store. All mutating and state-advancing operations take _FileLock."""

    def __init__(
        self,
        root,
        now_fn=None,
        *,
        master_key_hex: str | None = None,
        strict_clock_guard: bool = True,
    ):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._store_path = self.root / "store.json"
        self._raw_now = now_fn or (lambda: datetime.now(timezone.utc))
        self._master_key_hex = master_key_hex
        self._strict_clock_guard = bool(strict_clock_guard)
        self._cached_mk: tuple[bytes, str] | None = None

    def _now(self) -> datetime:
        return _ensure_utc(self._raw_now())

    def _master_key(self) -> tuple[bytes, str]:
        if self._cached_mk is None:
            try:
                self._cached_mk = load_or_create_master_key(self.root, env_hex=self._master_key_hex)
            except CryptoError as exc:
                raise CapsuleError(str(exc)) from exc
        return self._cached_mk

    # -- store load / migration / save -----------------------------------
    def _empty_store(self) -> dict:
        return {
            "version": STORE_VERSION,
            "cipher": ALG_ID,
            "next_id": 1,
            "last_activity_at": None,
            "clock_high_water": None,
            "clock_rollbacks": [],
            "clock_guard_active": False,
            "capsules": [],
            "deletions": [],
        }

    def _load(self) -> dict:
        if not self._store_path.exists():
            return self._empty_store()
        try:
            data = json.loads(self._store_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raise CapsuleError(
                "store.json is corrupt — refusing to touch it "
                "(back it up, fix or delete it by hand)"
            )
        except OSError as exc:
            raise CapsuleError(f"store.json could not be read: {exc} — refusing to touch it")
        if not isinstance(data, dict) or "capsules" not in data:
            raise CapsuleError("store.json has an unexpected shape — refusing to touch it")
        if not isinstance(data.get("next_id"), int) or isinstance(data.get("next_id"), bool):
            raise CapsuleError("store.json has an unexpected shape — refusing to touch it")
        if not isinstance(data["capsules"], list) or not all(
            self._valid_row(c) for c in data["capsules"]
        ):
            raise CapsuleError("store.json has an unexpected shape — refusing to touch it")
        self._verify_store_mac(data)
        data.setdefault("version", 1)
        data.setdefault("deletions", [])
        data.setdefault("last_activity_at", None)
        data.setdefault("clock_high_water", None)
        data.setdefault("clock_rollbacks", [])
        data.setdefault("clock_guard_active", False)
        return data

    @staticmethod
    def _valid_row(c) -> bool:
        """Shape + scalar-type validation for both v1 (plaintext) and v2 (encrypted) rows."""
        if not isinstance(c, dict):
            return False
        if not _ID_RE.fullmatch(str(c.get("id", ""))):
            return False
        has_v1_msg = isinstance(c.get("message"), str)
        has_v2_env = isinstance(c.get("sealed_payload"), dict) and c["sealed_payload"].get("v") == 2
        if not (has_v1_msg or has_v2_env):
            return False
        if c.get("status") not in STATUSES:
            return False
        cond = c.get("condition")
        if not isinstance(cond, dict) or cond.get("type") not in CONDITION_TYPES:
            return False
        if cond.get("type") == "date" and not isinstance(cond.get("date"), str):
            return False
        if cond.get("type") == "silence" and (
            not isinstance(cond.get("days"), int) or isinstance(cond.get("days"), bool)
        ):
            return False
        for field in ("grace_days", "delete_days", "attachment_count"):
            v = c.get(field)
            if v is not None and (not isinstance(v, int) or isinstance(v, bool)):
                return False
        for field in (
            "sealed_at",
            "grace_started_at",
            "grace_ends_at",
            "pending_deletion_at",
            "delete_after",
            "opened_at",
        ):
            v = c.get(field)
            if v is not None and not isinstance(v, str):
                return False
        tags = c.get("tags")
        if tags is not None and (not isinstance(tags, list) or not all(isinstance(t, str) for t in tags)):
            return False
        return True

    def _migrate_v1_to_v2_locked(self, data: dict) -> bool:
        """Upgrade a v1 plaintext store in-place to v2 encrypted envelopes.

        Creates a 0o600 pre-migration backup (store.json.v1.bak) on first upgrade.
        """
        needs_upgrade = data.get("version", 1) < STORE_VERSION or any(
            "message" in c and "sealed_payload" not in c for c in data["capsules"]
        )
        if not needs_upgrade:
            return False

        # Preserve a 0o600 backup of the pre-migration v1 file once.
        backup_path = self.root / "store.json.v1.bak"
        if self._store_path.exists() and not backup_path.exists():
            _atomic_write(backup_path, self._store_path.read_text(encoding="utf-8"))

        mk, _ = self._master_key()
        for capsule in data["capsules"]:
            capsule.setdefault("tags", [])
            capsule.setdefault("attachment_count", 0)
            if "sealed_payload" not in capsule and isinstance(capsule.get("message"), str):
                payload = {"message": capsule["message"], "attachments": []}
                try:
                    mode, env = seal_payload(
                        payload,
                        capsule_id=capsule["id"],
                        condition=capsule["condition"],
                        sealed_at=capsule.get("sealed_at", ""),
                        sealed_by=capsule.get("sealed_by", ""),
                        master_key=mk,
                    )
                except CryptoError as exc:
                    raise CapsuleError(f"v1->v2 migration failed for {capsule['id']}: {exc}") from exc
                capsule["seal_mode"] = mode
                capsule["sealed_payload"] = env
                del capsule["message"]
        data["version"] = STORE_VERSION
        data["cipher"] = ALG_ID
        return True

    def migrate(self) -> dict:
        """Explicitly migrate a v1 plaintext store to v2 encrypted storage."""
        with _FileLock(self.root):
            data = self._load()
            migrated = self._migrate_v1_to_v2_locked(data)
            if migrated:
                self._save(data)
        return {
            "ok": True,
            "migrated": migrated,
            "version": STORE_VERSION,
            "cipher": ALG_ID,
            "capsule_count": len(data["capsules"]),
        }

    def _decrypt_capsule_payload(self, capsule: dict, passphrase: str | None = None) -> dict:
        if "sealed_payload" in capsule:
            mode = capsule["sealed_payload"].get("mode", "vault")
            mk = self._master_key()[0] if mode == "vault" else None
            try:
                return unseal_payload(
                    capsule["sealed_payload"],
                    capsule_id=capsule["id"],
                    condition=capsule["condition"],
                    sealed_at=capsule.get("sealed_at", ""),
                    sealed_by=capsule.get("sealed_by", ""),
                    master_key=mk,
                    passphrase=passphrase,
                )
            except CryptoError as exc:
                raise CapsuleError(
                    str(exc),
                    details={"status": capsule["status"], "seal_mode": mode},
                ) from exc
        # Fallback for unmigrated v1 row read in read-only path
        return {"message": capsule.get("message", ""), "attachments": []}

    # -- control-plane integrity (F1) --------------------------------------
    # Capsule bodies are AEAD-sealed, but status / conditions / timestamps / last_activity_at
    # live in plaintext JSON. store_mac is an HMAC-SHA256 over the whole store (minus the mac
    # itself), keyed by a subkey of the master key: a plaintext edit made without the key
    # is detected and fails closed. It does NOT stop an attacker who can read the key
    # (the on-disk .timecapsule.key tier) or who restores an older valid store+mac pair.
    def _store_mac_key(self) -> bytes:
        key, _ = self._master_key()
        return hmac.new(key, b"timecapsule/store-mac/v1", hashlib.sha256).digest()

    def _compute_store_mac(self, data: dict) -> str:
        body = {k: v for k, v in data.items() if k != "store_mac"}
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return hmac.new(self._store_mac_key(), raw, hashlib.sha256).hexdigest()

    def _verify_store_mac(self, data: dict) -> None:
        mac = data.get("store_mac")
        if mac is None:
            return  # legacy / pre-F1 store: accepted once, signed on next save
        if not isinstance(mac, str) or not hmac.compare_digest(mac, self._compute_store_mac(data)):
            raise CapsuleError(
                "store.json failed its integrity check (edited outside the plugin, or the wrong "
                "master key) — refusing to release or change anything. Restore the store from a "
                "backup, or supply the correct TIMECAPSULE_MASTER_KEY."
            )

    def _save(self, data: dict) -> None:
        data["store_mac"] = self._compute_store_mac(data)
        _atomic_write(self._store_path, json.dumps(data, indent=2, ensure_ascii=False))

    # -- state machine ----------------------------------------------------
    def _condition_met(self, capsule: dict, now: datetime, last_activity: str | None) -> bool:
        cond = capsule["condition"]
        ctype = cond["type"]
        if ctype == "date":
            return now >= _parse_dt(cond["date"])
        if ctype == "silence":
            if not last_activity:
                return False
            return (now - _parse_dt(last_activity)) >= timedelta(days=cond["days"])
        return False

    def _clock_watch(self, data: dict, now: datetime) -> bool:
        """Detect backward clock jumps > CLOCK_ROLLBACK_TOLERANCE_S.

        Compares parsed UTC datetimes (never lexicographical strings).
        When ``strict_clock_guard`` is enabled, a rollback activates
        ``clock_guard_active`` which holds date/silence releases until
        explicitly acknowledged via ``acknowledge_clock_rollback()``.
        """
        changed = False
        high = data.get("clock_high_water")
        hw: datetime | None = None
        if high is not None:
            try:
                hw = _parse_dt(high)
            except CapsuleError:
                hw = None
        if hw is not None:
            delta = (now - hw).total_seconds()
            if delta < -CLOCK_ROLLBACK_TOLERANCE_S:
                log = data.setdefault("clock_rollbacks", [])
                if not log or log[-1].get("high_water") != high:
                    log.append({
                        "detected_at": _dt(now),
                        "now": _dt(now),
                        "high_water": high,
                        "delta_s": int(delta),
                    })
                    del log[:-CLOCK_ROLLBACK_LOG_MAX]
                    changed = True
                if self._strict_clock_guard and not data.get("clock_guard_active"):
                    data["clock_guard_active"] = True
                    changed = True
        if hw is None or now > hw:
            data["clock_high_water"] = _dt(now)
            changed = True
        return changed

    def _guard_blocks_release(self, data: dict) -> bool:
        return self._strict_clock_guard and bool(data.get("clock_guard_active"))

    def acknowledge_clock_rollback(self) -> dict:
        """Operator escape hatch: acknowledge a detected clock rollback and reset high-water."""
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            was_active = bool(data.get("clock_guard_active"))
            data["clock_guard_active"] = False
            data["clock_high_water"] = _dt(now)
            self._save(data)
        return {
            "ok": True,
            "was_active": was_active,
            "clock_guard_active": False,
            "clock_high_water": data["clock_high_water"],
        }

    def _refresh(self, data: dict, now: datetime) -> bool:
        """Advance statuses lazily. Holds time-based releases if clock guard is active."""
        changed = False
        held = self._guard_blocks_release(data)
        kept = []
        for capsule in data["capsules"]:
            status = capsule["status"]
            if not held:
                if status == "sealed" and self._condition_met(capsule, now, data.get("last_activity_at")):
                    capsule["status"] = "grace"
                    capsule["grace_started_at"] = _dt(now)
                    capsule["grace_ends_at"] = _dt(now + timedelta(days=capsule.get("grace_days", 3)))
                    changed = True
                    status = "grace"
                if status == "grace":
                    ends = _parse_dt(capsule["grace_ends_at"]) if capsule.get("grace_ends_at") else None
                    if ends is not None and now >= ends:
                        capsule["status"] = "open"
                        capsule["grace_started_at"] = None
                        capsule["grace_ends_at"] = None
                        changed = True
            if capsule["status"] == "pending-deletion":
                after = _parse_dt(capsule["delete_after"]) if capsule.get("delete_after") else None
                if after is not None and now >= after:
                    data["deletions"].append({
                        "id": capsule["id"],
                        "label": capsule.get("label", ""),
                        "sealed_by": capsule.get("sealed_by", ""),
                        "sealed_at": capsule.get("sealed_at", ""),
                        "deleted_at": _dt(now),
                        "reason": "deletion countdown expired",
                        "pending_deletion_at": capsule.get("pending_deletion_at"),
                        "was_opened": bool(capsule.get("opened_at")),
                        "condition_type": capsule.get("condition", {}).get("type"),
                        "seal_mode": capsule.get("seal_mode", "vault"),
                    })
                    # Drop encrypted envelope + wrapped DEK from memory before discarding
                    capsule.pop("sealed_payload", None)
                    capsule.pop("message", None)
                    changed = True
                    continue
            kept.append(capsule)
        data["capsules"] = kept
        return changed

    def _touch(self, data: dict, now: datetime) -> None:
        data["last_activity_at"] = _dt(now)

    def _find(self, data: dict, capsule_id: str) -> dict:
        _check_id(capsule_id)
        for capsule in data["capsules"]:
            if capsule["id"] == capsule_id:
                return capsule
        raise CapsuleError(f"no such capsule: {capsule_id}")

    # -- public operations -----------------------------------------------
    def seal(
        self,
        message: str,
        condition_type: str,
        release_date: str | None = None,
        silence_days: int | None = None,
        grace_days: int = 3,
        delete_days: int = 7,
        author: str = "",
        label: str = "",
        *,
        passphrase: str | None = None,
        tags: list[str] | None = None,
        attachments: list[dict] | None = None,
    ) -> dict:
        if not isinstance(message, str) or not message.strip():
            raise CapsuleError("message is required")
        if len(message) > MESSAGE_MAX:
            raise CapsuleError(f"message exceeds {MESSAGE_MAX} characters")
        if condition_type not in CONDITION_TYPES:
            raise CapsuleError(f"release_condition must be one of {CONDITION_TYPES}")
        if label and len(label) > LABEL_MAX:
            raise CapsuleError(f"label exceeds {LABEL_MAX} characters")
        if passphrase is not None:
            if not isinstance(passphrase, str):
                raise CapsuleError("passphrase must be a string")
            if len(passphrase) > PASSPHRASE_MAX:
                raise CapsuleError(f"passphrase exceeds {PASSPHRASE_MAX} characters")
            if passphrase == "":
                passphrase = None

        grace_days = _int_arg("grace_days", grace_days, 0, GRACE_DAYS_MAX)
        delete_days = _int_arg("delete_days", delete_days, DELETE_DAYS_MIN, DELETE_DAYS_MAX)
        clean_tags = _normalize_tags(tags)
        prepared_attachments = _prepare_attachments(attachments)

        condition: dict = {"type": condition_type}
        if condition_type == "date":
            if not release_date:
                raise CapsuleError("release_condition 'date' needs release_date (ISO 8601)")
            condition["date"] = _dt(_parse_dt(release_date))
        elif condition_type == "silence":
            if silence_days is None:
                raise CapsuleError("release_condition 'silence' needs silence_days")
            silence_days = _int_arg("silence_days", silence_days, SILENCE_DAYS_MIN, SILENCE_DAYS_MAX)
            condition["days"] = silence_days

        with _FileLock(self.root):
            data = self._load()
            self._migrate_v1_to_v2_locked(data)
            now = self._now()
            self._clock_watch(data, now)
            self._refresh(data, now)
            if len(data["capsules"]) >= MAX_CAPSULES:
                raise CapsuleError(
                    f"store holds the maximum of {MAX_CAPSULES} capsules — "
                    "open or delete one first"
                )
            capsule_id = f"cap-{data['next_id']:04d}"
            data["next_id"] += 1
            sealed_at = _dt(now)
            sealed_by = (author or "").strip()

            mk = self._master_key()[0] if not passphrase else None
            payload = {"message": message, "attachments": prepared_attachments}
            try:
                seal_mode, envelope = seal_payload(
                    payload,
                    capsule_id=capsule_id,
                    condition=condition,
                    sealed_at=sealed_at,
                    sealed_by=sealed_by,
                    master_key=mk,
                    passphrase=passphrase,
                )
            except CryptoError as exc:
                raise CapsuleError(f"encryption failed: {exc}") from exc

            capsule = {
                "id": capsule_id,
                "label": (label or "").strip(),
                "tags": clean_tags,
                "sealed_by": sealed_by,
                "sealed_at": sealed_at,
                "condition": condition,
                "grace_days": grace_days,
                "delete_days": delete_days,
                "status": "sealed",
                "seal_mode": seal_mode,
                "attachment_count": len(prepared_attachments),
                "sealed_payload": envelope,
                "grace_started_at": None,
                "grace_ends_at": None,
                "pending_deletion_at": None,
                "delete_after": None,
                "opened_at": None,
            }
            data["capsules"].append(capsule)
            self._touch(data, now)
            self._save(data)
        return {"sealed": True, **_public(capsule)}

    def list_capsules(
        self,
        status_filter: str | None = None,
        *,
        tag: str | None = None,
        query: str | None = None,
    ) -> dict:
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            changed = self._clock_watch(data, now)
            if self._refresh(data, now):
                changed = True
            if changed:
                self._save(data)
        capsules = [_public(c) for c in data["capsules"]]
        if status_filter:
            if status_filter not in STATUSES:
                raise CapsuleError(f"status must be one of {STATUSES}")
            capsules = [c for c in capsules if c["status"] == status_filter]
        if tag:
            t = tag.strip().lower()
            capsules = [c for c in capsules if t in c.get("tags", [])]
        if query:
            q = query.strip().lower()
            if q:
                capsules = [
                    c for c in capsules
                    if q in c["id"].lower()
                    or q in c.get("label", "").lower()
                    or q in c.get("sealed_by", "").lower()
                    or any(q in tg for tg in c.get("tags", []))
                ]
        return {"capsules": capsules, "count": len(capsules)}

    def inspect_capsule(self, capsule_id: str, passphrase: str | None = None) -> dict:
        """Read-only inspection for the UI.

        Runs lazy refresh without calling _touch (so viewing never resets the
        silence clock and never releases a manual capsule). Returns content
        ONLY when status == 'open' (and decrypted cleanly).
        """
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            changed = self._clock_watch(data, now)
            if self._refresh(data, now):
                changed = True
            if changed:
                self._save(data)
            capsule = self._find(data, capsule_id)
            out = {"ok": True, **_public(capsule)}
            if capsule["status"] != "open":
                out["content"] = None
                out["attachments"] = []
                out["requires_passphrase"] = capsule.get("seal_mode") == "passphrase"
                return out

            mode = capsule.get("seal_mode", "vault")
            if mode == "passphrase" and not passphrase:
                out["content"] = None
                out["attachments"] = []
                out["requires_passphrase"] = True
                return out

            payload = self._decrypt_capsule_payload(capsule, passphrase=passphrase)
            out["content"] = payload.get("message", "")
            out["attachments"] = payload.get("attachments", [])
            out["requires_passphrase"] = False
            return out

    def _refuse(self, message: str, capsule: dict, now: datetime, eligible_at: datetime | None = None, extra: dict | None = None):
        details: dict = {"status": capsule["status"], "seal_mode": capsule.get("seal_mode", "vault")}
        if eligible_at is not None:
            details["eligible_at"] = _dt(eligible_at)
            details["remaining_seconds"] = max(0, int((eligible_at - now).total_seconds()))
        if extra:
            details.update(extra)
        raise CapsuleError(message, details=details)

    def open_capsule(self, capsule_id: str, author: str = "", *, passphrase: str | None = None) -> dict:
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            self._clock_watch(data, now)
            self._refresh(data, now)
            capsule = self._find(data, capsule_id)
            self._touch(data, now)
            status = capsule["status"]
            if status == "pending-deletion":
                self._save(data)
                self._refuse(
                    f"{capsule_id} is pending deletion (gone {capsule['delete_after']}) — "
                    "restore it first if you want it back",
                    capsule,
                    now,
                    eligible_at=_parse_dt(capsule["delete_after"]) if capsule.get("delete_after") else None,
                )
            if status == "open":
                payload = self._decrypt_capsule_payload(capsule, passphrase=passphrase)
                capsule["opened_at"] = capsule.get("opened_at") or _dt(now)
                self._save(data)
                return {
                    "ok": True,
                    "id": capsule_id,
                    "label": capsule.get("label", ""),
                    "tags": list(capsule.get("tags") or []),
                    "seal_mode": capsule.get("seal_mode", "vault"),
                    "content": payload.get("message", ""),
                    "attachments": payload.get("attachments", []),
                    "opened_at": capsule["opened_at"],
                }
            if status == "grace":
                self._save(data)
                if self._guard_blocks_release(data):
                    self._refuse(
                        f"{capsule_id} is held in grace because a system clock rollback was detected — "
                        "acknowledge the rollback before releasing time-gated capsules",
                        capsule,
                        now,
                        extra={"clock_guard_active": True},
                    )
                self._refuse(
                    f"{capsule_id} is in grace until {capsule['grace_ends_at']} — "
                    "the sealer can re-seal it, or wait for the grace to end",
                    capsule,
                    now,
                    eligible_at=_parse_dt(capsule["grace_ends_at"]) if capsule.get("grace_ends_at") else None,
                )

            # status == "sealed"
            cond = capsule["condition"]
            if cond["type"] == "manual":
                sealed_by = capsule.get("sealed_by", "")
                if sealed_by and (author or "").strip() != sealed_by:
                    self._save(data)
                    self._refuse(
                        f"{capsule_id} is manual-release and was sealed by {sealed_by} — "
                        "only the sealer can release it",
                        capsule,
                        now,
                    )
                capsule["status"] = "grace"
                capsule["grace_started_at"] = _dt(now)
                capsule["grace_ends_at"] = _dt(now + timedelta(days=capsule.get("grace_days", 3)))
                if capsule.get("grace_days", 3) == 0:
                    capsule["status"] = "open"
                    capsule["grace_started_at"] = None
                    capsule["grace_ends_at"] = None
                else:
                    self._refresh(data, now)
                if capsule["status"] == "open":
                    payload = self._decrypt_capsule_payload(capsule, passphrase=passphrase)
                    capsule["opened_at"] = _dt(now)
                    self._save(data)
                    return {
                        "ok": True,
                        "id": capsule_id,
                        "label": capsule.get("label", ""),
                        "tags": list(capsule.get("tags") or []),
                        "seal_mode": capsule.get("seal_mode", "vault"),
                        "content": payload.get("message", ""),
                        "attachments": payload.get("attachments", []),
                        "opened_at": capsule["opened_at"],
                    }
                self._save(data)
                self._refuse(
                    f"{capsule_id} released into grace until {capsule['grace_ends_at']} — "
                    "call open again after the grace ends",
                    capsule,
                    now,
                    eligible_at=_parse_dt(capsule["grace_ends_at"]) if capsule.get("grace_ends_at") else None,
                )

            if self._guard_blocks_release(data) and self._condition_met(capsule, now, data.get("last_activity_at")):
                self._save(data)
                self._refuse(
                    f"{capsule_id} is held because a system clock rollback was detected — "
                    "acknowledge the rollback before releasing time-gated capsules",
                    capsule,
                    now,
                    extra={"clock_guard_active": True},
                )

            if cond["type"] == "date":
                self._save(data)
                self._refuse(
                    f"{capsule_id} is sealed until {cond['date']} — "
                    "the date has not arrived yet",
                    capsule,
                    now,
                    eligible_at=_parse_dt(cond["date"]),
                )

            # silence, not yet met
            last = data.get("last_activity_at")
            self._save(data)
            eligible = None
            if last:
                try:
                    eligible = _parse_dt(last) + timedelta(days=cond["days"])
                except CapsuleError:
                    eligible = None
            self._refuse(
                f"{capsule_id} is sealed until {cond['days']} days of silence — "
                f"last activity was {last or 'never'}",
                capsule,
                now,
                eligible_at=eligible,
            )

    def delete_capsule(self, capsule_id: str, delete_days: int | None = None) -> dict:
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            self._clock_watch(data, now)
            self._refresh(data, now)
            capsule = self._find(data, capsule_id)
            if capsule["status"] == "pending-deletion":
                return {
                    "ok": True,
                    "id": capsule_id,
                    "status": "pending-deletion",
                    "delete_after": capsule["delete_after"],
                    "note": "already pending deletion",
                }
            if delete_days is not None:
                delete_days = _int_arg("delete_days", delete_days, DELETE_DAYS_MIN, DELETE_DAYS_MAX)
            else:
                delete_days = capsule.get("delete_days", 7)
            capsule["status"] = "pending-deletion"
            capsule["pending_deletion_at"] = _dt(now)
            capsule["delete_after"] = _dt(now + timedelta(days=delete_days))
            capsule["grace_started_at"] = None
            capsule["grace_ends_at"] = None
            self._touch(data, now)
            self._save(data)
        return {
            "ok": True,
            "id": capsule_id,
            "status": "pending-deletion",
            "delete_after": capsule["delete_after"],
            "note": f"restore within {delete_days} days or it is deleted and announced",
        }

    def restore_capsule(self, capsule_id: str) -> dict:
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            self._clock_watch(data, now)
            self._refresh(data, now)
            capsule = self._find(data, capsule_id)
            if capsule["status"] != "pending-deletion":
                raise CapsuleError(f"{capsule_id} is not pending deletion (status: {capsule['status']})")
            capsule["status"] = "sealed"
            capsule["pending_deletion_at"] = None
            capsule["delete_after"] = None
            self._touch(data, now)
            self._save(data)
        return {
            "ok": True,
            "id": capsule_id,
            "status": "sealed",
            "note": "restored — the release condition still applies",
        }

    def reseal_capsule(self, capsule_id: str, author: str = "") -> dict:
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            self._clock_watch(data, now)
            self._refresh(data, now)
            capsule = self._find(data, capsule_id)
            if capsule["status"] != "grace":
                raise CapsuleError(
                    f"{capsule_id} is not in grace (status: {capsule['status']}) — "
                    "only a capsule in grace can be re-sealed"
                )
            sealed_by = capsule.get("sealed_by", "")
            if sealed_by and (author or "").strip() != sealed_by:
                raise CapsuleError(
                    f"{capsule_id} was sealed by {sealed_by} — only the sealer can re-seal it"
                )
            capsule["status"] = "sealed"
            capsule["grace_started_at"] = None
            capsule["grace_ends_at"] = None
            self._touch(data, now)
            self._save(data)
        return {
            "ok": True,
            "id": capsule_id,
            "status": "sealed",
            "note": "re-sealed — the release condition still applies; a date "
                    "capsule past its date re-enters grace on the next observation",
        }

    def search_open(self, query: str, *, tag: str | None = None, limit: int = 20) -> dict:
        """Full-text search across OPEN capsules ONLY.

        Sealed, grace, and pending-deletion capsules are NEVER decrypted or
        searched, preventing any search-oracle leak. Passphrase-sealed open
        capsules are skipped for content matching (only metadata matched) and
        flagged as ``passphrase_skipped``.
        """
        if not isinstance(query, str) or not query.strip():
            raise CapsuleError("search query is required")
        limit = _int_arg("limit", limit, 1, MAX_CAPSULES)
        needle = query.strip().lower()
        tag_filter = tag.strip().lower() if tag else None

        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            changed = self._clock_watch(data, now)
            if self._refresh(data, now):
                changed = True
            if changed:
                self._save(data)

            matches = []
            passphrase_skipped = 0
            for capsule in data["capsules"]:
                if capsule["status"] != "open":
                    continue
                if tag_filter and tag_filter not in (capsule.get("tags") or []):
                    continue
                label = capsule.get("label", "")
                tags_list = capsule.get("tags") or []
                sealed_by = capsule.get("sealed_by", "")
                meta_hit = (
                    needle in label.lower()
                    or needle in sealed_by.lower()
                    or any(needle in t.lower() for t in tags_list)
                )
                content_hit = False
                snippet = ""
                mode = capsule.get("seal_mode", "vault")
                if mode == "passphrase":
                    passphrase_skipped += 1
                else:
                    payload = self._decrypt_capsule_payload(capsule)
                    msg = payload.get("message", "")
                    idx = msg.lower().find(needle)
                    if idx != -1:
                        content_hit = True
                        start = max(0, idx - 60)
                        end = min(len(msg), idx + len(needle) + 100)
                        snippet = ("..." if start > 0 else "") + msg[start:end] + ("..." if end < len(msg) else "")
                if meta_hit or content_hit:
                    matches.append({
                        **_public(capsule),
                        "matched_in": [
                            k for k, hit in (("metadata", meta_hit), ("content", content_hit)) if hit
                        ],
                        "snippet": snippet,
                    })
                    if len(matches) >= limit:
                        break

        return {
            "ok": True,
            "query": query.strip(),
            "matches": matches,
            "count": len(matches),
            "passphrase_open_skipped": passphrase_skipped,
        }

    def export_open(self, capsule_id: str | None = None, *, passphrase: str | None = None) -> dict:
        """Export one open capsule or all open vault capsules as a portable bundle."""
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            changed = self._clock_watch(data, now)
            if self._refresh(data, now):
                changed = True
            if changed:
                self._save(data)

            targets: list[dict] = []
            skipped_passphrase: list[str] = []
            if capsule_id:
                cap = self._find(data, capsule_id)
                if cap["status"] != "open":
                    raise CapsuleError(
                        f"{capsule_id} is {cap['status']} — only open capsules can be exported",
                        details={"status": cap["status"]},
                    )
                targets.append(cap)
            else:
                for cap in data["capsules"]:
                    if cap["status"] != "open":
                        continue
                    if cap.get("seal_mode") == "passphrase" and not passphrase:
                        skipped_passphrase.append(cap["id"])
                        continue
                    targets.append(cap)

            exported: list[dict] = []
            for cap in targets:
                payload = self._decrypt_capsule_payload(cap, passphrase=passphrase)
                exported.append({
                    "original_id": cap["id"],
                    "label": cap.get("label", ""),
                    "tags": list(cap.get("tags") or []),
                    "sealed_by": cap.get("sealed_by", ""),
                    "sealed_at": cap.get("sealed_at", ""),
                    "opened_at": cap.get("opened_at"),
                    "condition": cap["condition"],
                    "grace_days": cap.get("grace_days", 3),
                    "delete_days": cap.get("delete_days", 7),
                    "message": payload.get("message", ""),
                    "attachments": payload.get("attachments", []),
                })

        bundle = {
            "format": EXPORT_FORMAT,
            "exported_at": _dt(now),
            "count": len(exported),
            "sha256": _bundle_checksum(exported),
            "capsules": exported,
        }
        if skipped_passphrase:
            bundle["skipped_passphrase_ids"] = skipped_passphrase
        return {"ok": True, "bundle": bundle}

    def import_capsules(self, bundle: dict, *, passphrase: str | None = None) -> dict:
        """Import open capsules from a validated export bundle with fresh monotonic IDs."""
        if not isinstance(bundle, dict) or bundle.get("format") != EXPORT_FORMAT:
            raise CapsuleError(f"unsupported import format (expected {EXPORT_FORMAT!r})")
        items = bundle.get("capsules")
        if not isinstance(items, list) or not items:
            raise CapsuleError("import bundle contains no capsules")
        expected_hash = bundle.get("sha256")
        if expected_hash and expected_hash != _bundle_checksum(items):
            raise CapsuleError("import bundle checksum mismatch — refusing tampered bundle")

        # Pre-validate all entries before taking the lock
        validated: list[dict] = []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise CapsuleError(f"bundle capsule #{idx} is not an object")
            msg = item.get("message")
            if not isinstance(msg, str) or not msg.strip() or len(msg) > MESSAGE_MAX:
                raise CapsuleError(f"bundle capsule #{idx} has invalid message length")
            label = str(item.get("label") or "").strip()
            if len(label) > LABEL_MAX:
                raise CapsuleError(f"bundle capsule #{idx} label exceeds {LABEL_MAX} characters")
            tags = _normalize_tags(item.get("tags"))
            attachments = _prepare_attachments(item.get("attachments"))
            cond = item.get("condition")
            if not isinstance(cond, dict) or cond.get("type") not in CONDITION_TYPES:
                cond = {"type": "manual"}
            grace_days = _int_arg("grace_days", item.get("grace_days", 3), 0, GRACE_DAYS_MAX)
            delete_days = _int_arg("delete_days", item.get("delete_days", 7), DELETE_DAYS_MIN, DELETE_DAYS_MAX)
            validated.append({
                "label": label,
                "tags": tags,
                "sealed_by": str(item.get("sealed_by") or "").strip(),
                "sealed_at": str(item.get("sealed_at") or ""),
                "opened_at": item.get("opened_at"),
                "condition": cond,
                "grace_days": grace_days,
                "delete_days": delete_days,
                "message": msg,
                "attachments": attachments,
            })

        imported_ids: list[str] = []
        with _FileLock(self.root):
            data = self._load()
            self._migrate_v1_to_v2_locked(data)
            now = self._now()
            self._clock_watch(data, now)
            self._refresh(data, now)
            if len(data["capsules"]) + len(validated) > MAX_CAPSULES:
                raise CapsuleError(
                    f"importing {len(validated)} capsule(s) would exceed the {MAX_CAPSULES}-capsule limit"
                )
            mk = self._master_key()[0] if not passphrase else None
            for entry in validated:
                capsule_id = f"cap-{data['next_id']:04d}"
                data["next_id"] += 1
                sealed_at = entry["sealed_at"] or _dt(now)
                opened_at = entry["opened_at"] or _dt(now)
                payload = {"message": entry["message"], "attachments": entry["attachments"]}
                seal_mode, env = seal_payload(
                    payload,
                    capsule_id=capsule_id,
                    condition=entry["condition"],
                    sealed_at=sealed_at,
                    sealed_by=entry["sealed_by"],
                    master_key=mk,
                    passphrase=passphrase,
                )
                data["capsules"].append({
                    "id": capsule_id,
                    "label": entry["label"],
                    "tags": entry["tags"],
                    "sealed_by": entry["sealed_by"],
                    "sealed_at": sealed_at,
                    "condition": entry["condition"],
                    "grace_days": entry["grace_days"],
                    "delete_days": entry["delete_days"],
                    "status": "open",
                    "seal_mode": seal_mode,
                    "attachment_count": len(entry["attachments"]),
                    "sealed_payload": env,
                    "grace_started_at": None,
                    "grace_ends_at": None,
                    "pending_deletion_at": None,
                    "delete_after": None,
                    "opened_at": opened_at,
                })
                imported_ids.append(capsule_id)
            self._touch(data, now)
            self._save(data)

        return {"ok": True, "imported_ids": imported_ids, "count": len(imported_ids)}

    def status(self) -> dict:
        with _FileLock(self.root):
            data = self._load()
            now = self._now()
            changed = self._clock_watch(data, now)
            if self._refresh(data, now):
                changed = True
            if changed:
                self._save(data)
        counts = {s: 0 for s in STATUSES}
        seal_modes = {"vault": 0, "passphrase": 0, "legacy-plaintext": 0}
        for capsule in data["capsules"]:
            counts[capsule["status"]] += 1
            mode = capsule.get("seal_mode", "legacy-plaintext" if "message" in capsule else "vault")
            seal_modes[mode] = seal_modes.get(mode, 0) + 1
        key_source = "env" if (self._master_key_hex or os.environ.get("TIMECAPSULE_MASTER_KEY", "").strip()) else "keyfile"
        return {
            "version": data.get("version", 1),
            "cipher": data.get("cipher", ALG_ID),
            "key_source": key_source,
            "counts": counts,
            "seal_modes": seal_modes,
            "total_capsules": len(data["capsules"]),
            "deletions_announced": len(data["deletions"]),
            "deletions": data["deletions"],
            "store_integrity": "mac-verified" if data.get("store_mac") else "unsigned-legacy",
            "last_activity_at": data.get("last_activity_at"),
            "clock": {
                "high_water": data.get("clock_high_water"),
                "rollbacks_detected": len(data.get("clock_rollbacks", [])),
                "last_rollback": (data.get("clock_rollbacks") or [None])[-1],
                "guard_active": self._guard_blocks_release(data),
                "strict_guard": self._strict_clock_guard,
            },
            "store": str(self._store_path),
        }
