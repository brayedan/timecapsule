"""Shared HTTP backend — FastAPI routes for Desktop UI and legacy Dashboard.

Mounted at /api/plugins/timecapsule/. Reads the same encrypted store.json and
plugin configuration (timecapsule_root, strict_clock_guard, master_key) used
by the agent tools, eliminating any split-brain root divergence.

Security invariants enforced identically to the agent tools:
  - Sealed, grace, and pending-deletion capsules NEVER return message content
    or attachment bytes/filenames.
  - Viewing a capsule (GET /capsules/{id} or POST /capsules/{id}/unlock) is
    read-only: it runs lazy state advancement without resetting the silence
    clock or releasing manual capsules.
  - Passphrases are accepted ONLY in POST JSON bodies, never in query strings.
  - Every state transition delegates directly to TimeCapsule public methods.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Imported without package context by Hermes's dashboard loader (no relative imports).
_PLUGIN_ROOT = str(Path(__file__).resolve().parent.parent)
if _PLUGIN_ROOT not in sys.path:
    sys.path.insert(0, _PLUGIN_ROOT)

from timecapsule_engine import CapsuleError, TimeCapsule  # noqa: E402


def _read_plugin_settings() -> dict:
    """Read plugins.entries.timecapsule.settings via Hermes's public config API."""
    try:
        from hermes_cli.config import load_config_readonly
        cfg = load_config_readonly() or {}
        if isinstance(cfg, dict):
            entries = (cfg.get("plugins") or {}).get("entries") or {}
            entry = entries.get("timecapsule") or {}
            settings = entry.get("settings") or {}
            if isinstance(settings, dict):
                return settings
    except Exception:
        pass
    return {}


def _resolve_root(settings: dict) -> str:
    configured = str(settings.get("timecapsule_root") or "").strip()
    if configured:
        return os.path.expanduser(configured)
    try:
        from plugins.plugin_storage import plugin_data_dir
        return str(plugin_data_dir("timecapsule"))
    except Exception:
        pass
    home = os.environ.get("HERMES_HOME")
    if home:
        return str(Path(home) / "plugin-data" / "timecapsule")
    return str(Path.home() / ".hermes" / "plugin-data" / "timecapsule")


def _timecapsule() -> TimeCapsule:
    settings = _read_plugin_settings()
    root = _resolve_root(settings)
    master_key = str(settings.get("master_key") or "").strip() or None
    strict_raw = settings.get("strict_clock_guard", True)
    strict = (
        strict_raw.strip().lower() not in ("0", "false", "no", "off")
        if isinstance(strict_raw, str)
        else bool(strict_raw)
    )
    return TimeCapsule(root, master_key_hex=master_key, strict_clock_guard=strict)


def _err_dict(exc: CapsuleError) -> dict:
    out: dict = {"ok": False, "error": str(exc)}
    if getattr(exc, "details", None):
        out["details"] = exc.details
    return out


async def _json_body(request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        return {}


router = None
try:
    from fastapi import APIRouter, Request

    router = APIRouter()

    @router.get("/capsules")
    def list_capsules(status: str | None = None, tag: str | None = None, q: str | None = None):
        try:
            return _timecapsule().list_capsules(status or None, tag=tag or None, query=q or None)
        except CapsuleError as e:
            return _err_dict(e)

    @router.get("/capsules/{capsule_id}")
    def show_capsule(capsule_id: str):
        """Read-only inspection. Returns content ONLY when open (and vault-mode)."""
        try:
            return _timecapsule().inspect_capsule(capsule_id)
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/capsules/{capsule_id}/unlock")
    async def unlock_capsule(capsule_id: str, request: Request):
        """Read-only passphrase decryption for an already-open passphrase capsule."""
        data = await _json_body(request)
        try:
            return _timecapsule().inspect_capsule(capsule_id, passphrase=data.get("passphrase"))
        except CapsuleError as e:
            return _err_dict(e)

    @router.get("/status")
    def status():
        try:
            return _timecapsule().status()
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/seal")
    async def seal(request: Request):
        data = await _json_body(request)
        try:
            return _timecapsule().seal(
                message=data.get("message") or "",
                condition_type=data.get("release_condition") or "",
                release_date=data.get("release_date"),
                silence_days=data.get("silence_days"),
                grace_days=data.get("grace_days", 3),
                delete_days=data.get("delete_days", 7),
                author=data.get("author") or "",
                label=data.get("label") or "",
                passphrase=data.get("passphrase"),
                tags=data.get("tags"),
                attachments=data.get("attachments"),
            )
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/capsules/{capsule_id}/open")
    async def open_capsule(capsule_id: str, request: Request):
        data = await _json_body(request)
        try:
            return _timecapsule().open_capsule(
                capsule_id,
                data.get("author") or "",
                passphrase=data.get("passphrase"),
            )
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/capsules/{capsule_id}/delete")
    async def delete_capsule(capsule_id: str, request: Request):
        data = await _json_body(request)
        try:
            return _timecapsule().delete_capsule(capsule_id, data.get("delete_days"))
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/capsules/{capsule_id}/restore")
    async def restore_capsule(capsule_id: str):
        try:
            return _timecapsule().restore_capsule(capsule_id)
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/capsules/{capsule_id}/reseal")
    async def reseal_capsule(capsule_id: str, request: Request):
        data = await _json_body(request)
        try:
            return _timecapsule().reseal_capsule(capsule_id, data.get("author") or "")
        except CapsuleError as e:
            return _err_dict(e)

    @router.get("/search")
    def search_open(q: str = "", tag: str | None = None, limit: int = 20):
        try:
            return _timecapsule().search_open(q, tag=tag or None, limit=limit)
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/export")
    async def export_open(request: Request):
        data = await _json_body(request)
        try:
            return _timecapsule().export_open(
                data.get("capsule_id") or None,
                passphrase=data.get("passphrase"),
            )
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/import")
    async def import_capsules(request: Request):
        data = await _json_body(request)
        try:
            return _timecapsule().import_capsules(
                data.get("bundle"),
                passphrase=data.get("passphrase"),
            )
        except CapsuleError as e:
            return _err_dict(e)

    @router.post("/clock/acknowledge")
    async def acknowledge_clock():
        try:
            return _timecapsule().acknowledge_clock_rollback()
        except CapsuleError as e:
            return _err_dict(e)

except ImportError:
    router = None
