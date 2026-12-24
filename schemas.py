"""JSON schemas for the ten Hermes timecapsule tools."""

TIMECAPSULE_SEAL = {
    "name": "timecapsule_seal",
    "description": (
        "Seal a message (and optional small file attachments) encrypted at rest "
        "until a release condition is met: a UTC date, N days of silence on the "
        "store, or the sealer's explicit manual release. Vault mode (default) "
        "encrypts under the store master key so date/silence capsules can open "
        "autonomously; providing a passphrase encrypts under a scrypt-derived "
        "key that is never stored and required to decrypt after opening."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "message": {
                "type": "string",
                "description": "Message to seal (max 20,000 characters).",
            },
            "release_condition": {
                "type": "string",
                "enum": ["date", "silence", "manual"],
                "description": (
                    "'date' = open after release_date (UTC); "
                    "'silence' = open after silence_days with no store activity; "
                    "'manual' = only the sealer can release it."
                ),
            },
            "release_date": {
                "type": "string",
                "description": "ISO 8601 date or UTC datetime (e.g. '2027-01-01T00:00:00Z'). Required when release_condition is 'date'.",
            },
            "silence_days": {
                "type": "integer",
                "description": "Days of silence before release (1..365). Required when release_condition is 'silence'.",
            },
            "grace_days": {
                "type": "integer",
                "description": "Days in grace before opening (0..30, default 3). The sealer can re-seal during grace.",
            },
            "delete_days": {
                "type": "integer",
                "description": "Days a pending deletion waits before it is permanent and announced (1..30, default 7).",
            },
            "author": {
                "type": "string",
                "description": "Who is sealing this capsule. Only the same author can release a manual capsule or re-seal during grace.",
            },
            "label": {
                "type": "string",
                "description": "Optional public label shown on the sealed capsule (max 100 chars). Visible while sealed.",
            },
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional public tags (up to 8; lowercase letters, digits, '-' or '_'). Visible while sealed.",
            },
            "passphrase": {
                "type": "string",
                "description": (
                    "Optional passphrase for passphrase-mode encryption. Never stored on disk; "
                    "must be supplied again to decrypt the capsule once it opens."
                ),
            },
            "attachments": {
                "type": "array",
                "description": "Optional small attachments (up to 5 files, 256 KiB each, 512 KiB total), encrypted inside the capsule.",
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Absolute path to a local regular file (symlinks rejected).",
                        },
                        "filename": {
                            "type": "string",
                            "description": "Attachment filename (required when supplying content_b64).",
                        },
                        "content_b64": {
                            "type": "string",
                            "description": "Base64-encoded file bytes (alternative to path).",
                        },
                        "mime_type": {
                            "type": "string",
                            "description": "Optional MIME type (auto-detected from filename if omitted).",
                        },
                    },
                },
            },
        },
        "required": ["message", "release_condition"],
    },
}

TIMECAPSULE_LIST = {
    "name": "timecapsule_list",
    "description": (
        "List capsules in the store. Returns metadata only — never message "
        "content or attachments. Supports filtering by status, tag, or metadata query."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "status": {
                "type": "string",
                "enum": ["sealed", "grace", "open", "pending-deletion"],
                "description": "Filter by status (optional).",
            },
            "tag": {
                "type": "string",
                "description": "Filter by exact public tag (optional).",
            },
            "query": {
                "type": "string",
                "description": "Case-insensitive filter across id, label, sealed_by, and tags (metadata only).",
            },
        },
    },
}

TIMECAPSULE_OPEN = {
    "name": "timecapsule_open",
    "description": (
        "Attempt to open a capsule. Returns decrypted content and attachments "
        "only if the capsule is open (or a manual capsule with grace_days=0 "
        "released by its sealer). Otherwise refuses and explains why."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "capsule_id": {
                "type": "string",
                "description": "Capsule id (e.g. 'cap-0001').",
            },
            "author": {
                "type": "string",
                "description": "Caller identity. Required to release a manual capsule that recorded an author.",
            },
            "passphrase": {
                "type": "string",
                "description": "Passphrase required to decrypt a passphrase-mode capsule once it is open.",
            },
        },
        "required": ["capsule_id"],
    },
}

TIMECAPSULE_DELETE = {
    "name": "timecapsule_delete",
    "description": (
        "Start a slow, announced deletion countdown for a capsule. Nothing "
        "disappears instantly: the capsule stays restorable until delete_days "
        "pass, after which its ciphertext is purged and a permanent entry is "
        "recorded in the deletion ledger."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "capsule_id": {
                "type": "string",
                "description": "Capsule id (e.g. 'cap-0001').",
            },
            "delete_days": {
                "type": "integer",
                "description": "Override countdown days (1..30). Defaults to the capsule's own delete_days.",
            },
        },
        "required": ["capsule_id"],
    },
}

TIMECAPSULE_RESTORE = {
    "name": "timecapsule_restore",
    "description": (
        "Cancel a pending deletion and restore the capsule to sealed status "
        "(its original release condition still applies)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "capsule_id": {
                "type": "string",
                "description": "Capsule id (e.g. 'cap-0001').",
            },
        },
        "required": ["capsule_id"],
    },
}

TIMECAPSULE_RESEAL = {
    "name": "timecapsule_reseal",
    "description": (
        "Pull a capsule in grace back to sealed status. Only works during "
        "grace, and only for the original sealer (if an author was recorded)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "capsule_id": {
                "type": "string",
                "description": "Capsule id (e.g. 'cap-0001').",
            },
            "author": {
                "type": "string",
                "description": "Caller identity. Must match sealed_by if one was recorded.",
            },
        },
        "required": ["capsule_id"],
    },
}

TIMECAPSULE_STATUS = {
    "name": "timecapsule_status",
    "description": (
        "Show store health: version, cipher, counts by status and seal mode, "
        "last activity timestamp, clock-rollback guard status, and announced deletions."
    ),
    "parameters": {
        "type": "object",
        "properties": {},
    },
}

TIMECAPSULE_SEARCH = {
    "name": "timecapsule_search",
    "description": (
        "Search across OPEN capsules only (metadata and vault-mode message text). "
        "Sealed, grace, and pending-deletion capsules are never decrypted or searched."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Case-insensitive search phrase.",
            },
            "tag": {
                "type": "string",
                "description": "Optional public tag filter.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of matches to return (1..100, default 20).",
            },
        },
        "required": ["query"],
    },
}

TIMECAPSULE_EXPORT = {
    "name": "timecapsule_export",
    "description": (
        "Export one open capsule (by capsule_id) or all open vault-mode capsules "
        "as a portable, SHA-256-checksummed JSON bundle. Refuses sealed, grace, "
        "and pending-deletion capsules."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "capsule_id": {
                "type": "string",
                "description": "Optional capsule id to export a single open capsule. Omit to export all open vault capsules.",
            },
            "passphrase": {
                "type": "string",
                "description": "Passphrase when exporting a passphrase-mode open capsule.",
            },
        },
    },
}

TIMECAPSULE_IMPORT = {
    "name": "timecapsule_import",
    "description": (
        "Import open capsules from a previously exported JSON bundle. Validates "
        "the bundle SHA-256 checksum, assigns fresh monotonic IDs, and encrypts "
        "each imported capsule under the local store's key (or an optional passphrase)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "bundle": {
                "type": "object",
                "description": "The export bundle object (format 'hermes-timecapsule-export-v1').",
            },
            "passphrase": {
                "type": "string",
                "description": "Optional passphrase to seal imported capsules in passphrase mode instead of vault mode.",
            },
        },
        "required": ["bundle"],
    },
}
