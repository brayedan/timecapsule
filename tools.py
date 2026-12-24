"""Tool handlers — the code that runs when the agent calls each tool.

Handlers receive args (dict), delegate to TimeCapsule, and ALWAYS return a
JSON string — success and errors alike. Never raise. Accept **kwargs for
forward compatibility with Hermes runtime metadata (task_id, session_id, ...).
"""

from __future__ import annotations

import json
from pathlib import Path

from . import schemas  # noqa: F401  (kept for the register() import surface)
from .timecapsule_engine import CapsuleError, TimeCapsule

_ROOT_OVERRIDE: str | None = None
_MASTER_KEY_OVERRIDE: str | None = None
_STRICT_CLOCK_GUARD: bool = True


def set_timecapsule_root(path: str | None) -> None:
    """Set store root override (preserved for backward compatibility)."""
    global _ROOT_OVERRIDE
    _ROOT_OVERRIDE = str(path).strip() if path else None


def set_timecapsule_config(
    *,
    root: str | None = None,
    master_key: str | None = None,
    strict_clock_guard: bool = True,
) -> None:
    """Configure store root, optional master key, and clock-rollback guard."""
    global _ROOT_OVERRIDE, _MASTER_KEY_OVERRIDE, _STRICT_CLOCK_GUARD
    _ROOT_OVERRIDE = str(root).strip() if root else None
    _MASTER_KEY_OVERRIDE = str(master_key).strip() if master_key else None
    _STRICT_CLOCK_GUARD = bool(strict_clock_guard)


def _resolve_root() -> str:
    if _ROOT_OVERRIDE:
        return _ROOT_OVERRIDE
    try:
        from plugins.plugin_storage import plugin_data_dir
        return str(plugin_data_dir("timecapsule"))
    except Exception:
        pass
    try:
        from hermes_constants import get_hermes_home
        return str(get_hermes_home() / "plugin-data" / "timecapsule")
    except Exception:
        pass
    return str(Path.home() / ".hermes" / "plugin-data" / "timecapsule")


def _timecapsule() -> TimeCapsule:
    return TimeCapsule(
        _resolve_root(),
        master_key_hex=_MASTER_KEY_OVERRIDE,
        strict_clock_guard=_STRICT_CLOCK_GUARD,
    )


def _ok(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _err(message: str, details: dict | None = None) -> str:
    payload: dict = {"ok": False, "error": message}
    if details:
        payload["details"] = details
    return json.dumps(payload, ensure_ascii=False)


def timecapsule_seal(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        return _ok(c.seal(
            message=args.get("message") or "",
            condition_type=args.get("release_condition") or "",
            release_date=args.get("release_date"),
            silence_days=args.get("silence_days"),
            grace_days=args.get("grace_days", 3),
            delete_days=args.get("delete_days", 7),
            author=args.get("author") or "",
            label=args.get("label") or "",
            passphrase=args.get("passphrase"),
            tags=args.get("tags"),
            attachments=args.get("attachments"),
        ))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_seal failed: {e}")


def timecapsule_list(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        return _ok(c.list_capsules(
            args.get("status"),
            tag=args.get("tag"),
            query=args.get("query"),
        ))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_list failed: {e}")


def timecapsule_open(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        capsule_id = args.get("capsule_id")
        if not capsule_id:
            return _err("capsule_id is required")
        return _ok(c.open_capsule(
            capsule_id,
            args.get("author") or "",
            passphrase=args.get("passphrase"),
        ))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_open failed: {e}")


def timecapsule_delete(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        capsule_id = args.get("capsule_id")
        if not capsule_id:
            return _err("capsule_id is required")
        return _ok(c.delete_capsule(capsule_id, args.get("delete_days")))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_delete failed: {e}")


def timecapsule_restore(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        capsule_id = args.get("capsule_id")
        if not capsule_id:
            return _err("capsule_id is required")
        return _ok(c.restore_capsule(capsule_id))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_restore failed: {e}")


def timecapsule_reseal(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        capsule_id = args.get("capsule_id")
        if not capsule_id:
            return _err("capsule_id is required")
        return _ok(c.reseal_capsule(capsule_id, args.get("author") or ""))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_reseal failed: {e}")


def timecapsule_status(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        return _ok(c.status())
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_status failed: {e}")


def timecapsule_search(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        query = args.get("query")
        if not query:
            return _err("query is required")
        return _ok(c.search_open(
            query,
            tag=args.get("tag"),
            limit=args.get("limit", 20),
        ))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_search failed: {e}")


def timecapsule_export(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        return _ok(c.export_open(
            args.get("capsule_id"),
            passphrase=args.get("passphrase"),
        ))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_export failed: {e}")


def timecapsule_import(args: dict, **kwargs) -> str:
    try:
        c = _timecapsule()
        bundle = args.get("bundle")
        if not isinstance(bundle, dict):
            return _err("bundle must be an export bundle object")
        return _ok(c.import_capsules(bundle, passphrase=args.get("passphrase")))
    except CapsuleError as e:
        return _err(str(e), details=getattr(e, "details", None))
    except Exception as e:
        return _err(f"timecapsule_import failed: {e}")
