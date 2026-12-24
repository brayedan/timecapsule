"""Hermes Agent plugin entry point — timecapsule (v0.2.0).

Registers ten agent tools under the ``timecapsule`` toolset and an operator
``/timecapsule`` slash command for store inspection, v1->v2 migration, and
acknowledging strict clock-rollback holds.
"""

from __future__ import annotations

from . import schemas, tools
from .timecapsule_engine import CapsuleError


def _format_slash_output(args_text: str) -> str:
    parts = (args_text or "").strip().split()
    sub = parts[0].lower() if parts else "status"

    try:
        c = tools._timecapsule()
        if sub == "status":
            st = c.status()
            counts = st["counts"]
            clk = st["clock"]
            lines = [
                f"Time Capsule Vault (store v{st['version']}, {st['cipher']}, key: {st['key_source']})",
                (
                    f"Capsules: {st['total_capsules']} total "
                    f"({counts['sealed']} sealed, {counts['grace']} grace, "
                    f"{counts['open']} open, {counts['pending-deletion']} pending deletion)"
                ),
                f"Last activity: {st['last_activity_at'] or 'never'}",
                f"Announced deletions: {st['deletions_announced']}",
            ]
            if clk["guard_active"]:
                lines.append(
                    "CLOCK GUARD ACTIVE: backward clock jump detected — "
                    "time-based releases are held. Run `/timecapsule ack-clock` to resume."
                )
            elif clk["rollbacks_detected"]:
                lines.append(f"Clock rollbacks recorded: {clk['rollbacks_detected']}")
            return "\n".join(lines)

        if sub == "list":
            status_filter = parts[1] if len(parts) > 1 else None
            res = c.list_capsules(status_filter)
            if not res["capsules"]:
                return "No capsules found."
            lines = [f"Capsules ({res['count']}):"]
            for cap in res["capsules"]:
                label = f" — {cap['label']}" if cap.get("label") else ""
                mode = " [passphrase]" if cap.get("seal_mode") == "passphrase" else ""
                lines.append(f"  {cap['id']}  [{cap['status']}]  {cap['condition']['type']}{mode}{label}")
            return "\n".join(lines)

        if sub == "ack-clock":
            res = c.acknowledge_clock_rollback()
            if res["was_active"]:
                return f"Clock-rollback hold cleared. High-water mark reset to {res['clock_high_water']}."
            return f"No clock-rollback hold was active. High-water mark set to {res['clock_high_water']}."

        if sub == "migrate":
            res = c.migrate()
            if res["migrated"]:
                return (
                    f"Migrated {res['capsule_count']} capsule(s) to store v{res['version']} "
                    f"({res['cipher']}). Pre-migration backup saved as store.json.v1.bak."
                )
            return f"Store is already at v{res['version']} ({res['capsule_count']} capsule(s))."

        return (
            "Usage: /timecapsule [status | list [status] | ack-clock | migrate]\n"
            "  status     — show vault counts, encryption mode, and clock guard state\n"
            "  list       — list capsule metadata (optional status filter)\n"
            "  ack-clock  — acknowledge a clock-rollback hold and resume time-gated releases\n"
            "  migrate    — explicitly upgrade a v1 plaintext store to v2 encrypted storage"
        )
    except CapsuleError as exc:
        return f"Time Capsule error: {exc}"
    except Exception as exc:
        return f"Time Capsule error: {exc}"


def _get_cfg(ctx, key: str, default=None):
    if hasattr(ctx, "get_config"):
        val = ctx.get_config(key, default)
        if val is not None:
            return val
    cfg = getattr(ctx, "plugin_config", None) or {}
    return cfg.get(key, default)


def register(ctx):
    """Called by Hermes at startup when the plugin is enabled."""
    root = _get_cfg(ctx, "timecapsule_root", "") or ""
    master_key = _get_cfg(ctx, "master_key", "") or ""
    strict_raw = _get_cfg(ctx, "strict_clock_guard", True)
    strict_clock_guard = (
        strict_raw.strip().lower() not in ("0", "false", "no", "off")
        if isinstance(strict_raw, str)
        else bool(strict_raw)
    )
    tools.set_timecapsule_config(
        root=root or None,
        master_key=master_key or None,
        strict_clock_guard=strict_clock_guard,
    )

    registrations = (
        ("timecapsule_seal", schemas.TIMECAPSULE_SEAL, tools.timecapsule_seal),
        ("timecapsule_list", schemas.TIMECAPSULE_LIST, tools.timecapsule_list),
        ("timecapsule_open", schemas.TIMECAPSULE_OPEN, tools.timecapsule_open),
        ("timecapsule_delete", schemas.TIMECAPSULE_DELETE, tools.timecapsule_delete),
        ("timecapsule_restore", schemas.TIMECAPSULE_RESTORE, tools.timecapsule_restore),
        ("timecapsule_reseal", schemas.TIMECAPSULE_RESEAL, tools.timecapsule_reseal),
        ("timecapsule_status", schemas.TIMECAPSULE_STATUS, tools.timecapsule_status),
        ("timecapsule_search", schemas.TIMECAPSULE_SEARCH, tools.timecapsule_search),
        ("timecapsule_export", schemas.TIMECAPSULE_EXPORT, tools.timecapsule_export),
        ("timecapsule_import", schemas.TIMECAPSULE_IMPORT, tools.timecapsule_import),
    )
    for name, schema, handler in registrations:
        ctx.register_tool(
            name=name,
            toolset="timecapsule",
            schema=schema,
            handler=handler,
            description=schema["description"],
        )

    if hasattr(ctx, "register_command"):
        try:
            ctx.register_command(
                "timecapsule",
                lambda args="", **kw: _format_slash_output(args),
                description="Inspect the Time Capsule vault, migrate v1 stores, or acknowledge clock-rollback holds.",
            )
        except Exception:
            pass
