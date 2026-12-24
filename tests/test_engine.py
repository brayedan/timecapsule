"""Comprehensive test suite for hermes-timecapsule v0.2.0."""

from __future__ import annotations

import base64
import importlib
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from crypto_seal import ALG_ID, CryptoError, seal_payload, unseal_payload  # noqa: E402
from timecapsule_engine import (  # noqa: E402
    ATTACHMENT_MAX_BYTES,
    EXPORT_FORMAT,
    MAX_CAPSULES,
    STORE_VERSION,
    CapsuleError,
    TimeCapsule,
)


class FakeClock:
    def __init__(self, start: datetime | None = None):
        self.now = start or datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


class TestCoreInvariants(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clock = FakeClock()
        self.tc = TimeCapsule(self.root, now_fn=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def test_date_capsule_lifecycle_and_seal_rule(self):
        release = (self.clock.now + timedelta(days=5)).isoformat()
        created = self.tc.seal(
            "secret birthday note",
            "date",
            release_date=release,
            grace_days=2,
            author="alice",
            label="Birthday",
            tags=["Personal", "2026"],
        )
        self.assertTrue(created["sealed"])
        self.assertEqual(created["id"], "cap-0001")
        self.assertEqual(created["status"], "sealed")
        self.assertEqual(created["tags"], ["personal", "2026"])
        self.assertNotIn("message", created)

        # Store on disk must contain ZERO plaintext
        raw_store = (self.root / "store.json").read_text(encoding="utf-8")
        self.assertNotIn("secret birthday note", raw_store)

        # Too early -> refused with structured details
        with self.assertRaises(CapsuleError) as ctx:
            self.tc.open_capsule("cap-0001")
        self.assertEqual(ctx.exception.details["status"], "sealed")
        self.assertIn("eligible_at", ctx.exception.details)

        # Read-only inspect returns metadata only while sealed
        insp = self.tc.inspect_capsule("cap-0001")
        self.assertIsNone(insp["content"])
        self.assertEqual(insp["attachments"], [])

        # Advance past release date -> enters grace (still unreadable)
        self.clock.advance(days=5, seconds=1)
        listed = self.tc.list_capsules()
        self.assertEqual(listed["capsules"][0]["status"], "grace")
        with self.assertRaises(CapsuleError) as ctx2:
            self.tc.open_capsule("cap-0001")
        self.assertEqual(ctx2.exception.details["status"], "grace")

        # Advance past grace -> open & decrypts cleanly
        self.clock.advance(days=2, seconds=1)
        opened = self.tc.open_capsule("cap-0001")
        self.assertTrue(opened["ok"])
        self.assertEqual(opened["content"], "secret birthday note")
        self.assertIsNotNone(opened["opened_at"])

    def test_silence_capsule_and_readonly_inspect_does_not_touch(self):
        self.tc.seal("dead man switch", "silence", silence_days=10, grace_days=1)
        self.clock.advance(days=8)
        # Inspecting must NOT reset last_activity_at
        insp = self.tc.inspect_capsule("cap-0001")
        self.assertEqual(insp["status"], "sealed")
        self.assertIsNone(insp["content"])

        self.clock.advance(days=2, seconds=1)
        # 10 days of silence elapsed -> grace
        self.assertEqual(self.tc.list_capsules()["capsules"][0]["status"], "grace")

        self.clock.advance(days=1, seconds=1)
        opened = self.tc.open_capsule("cap-0001")
        self.assertEqual(opened["content"], "dead man switch")

    def test_manual_capsule_sealer_check_and_zero_grace(self):
        self.tc.seal("manual note", "manual", grace_days=0, author="alice")
        with self.assertRaises(CapsuleError):
            self.tc.open_capsule("cap-0001", author="bob")
        opened = self.tc.open_capsule("cap-0001", author="alice")
        self.assertEqual(opened["content"], "manual note")

    def test_reseal_during_grace_only_for_sealer(self):
        self.tc.seal("manual grace", "manual", grace_days=3, author="alice")
        with self.assertRaises(CapsuleError):
            self.tc.open_capsule("cap-0001", author="alice")  # moves to grace
        with self.assertRaises(CapsuleError):
            self.tc.reseal_capsule("cap-0001", author="bob")
        res = self.tc.reseal_capsule("cap-0001", author="alice")
        self.assertEqual(res["status"], "sealed")

    def test_slow_announced_deletion_restore_and_monotonic_ids(self):
        self.tc.seal("first", "manual", delete_days=3)
        self.tc.delete_capsule("cap-0001")
        self.assertEqual(self.tc.list_capsules()["capsules"][0]["status"], "pending-deletion")
        self.tc.restore_capsule("cap-0001")
        self.assertEqual(self.tc.list_capsules()["capsules"][0]["status"], "sealed")

        # Delete again and let countdown expire
        self.tc.delete_capsule("cap-0001", delete_days=2)
        self.clock.advance(days=2, seconds=1)
        st = self.tc.status()
        self.assertEqual(st["total_capsules"], 0)
        self.assertEqual(st["deletions_announced"], 1)
        self.assertEqual(st["deletions"][0]["id"], "cap-0001")

        # Next ID must never reuse cap-0001
        c2 = self.tc.seal("second", "manual")
        self.assertEqual(c2["id"], "cap-0002")

    def test_strict_int_validation_and_fractional_iso(self):
        with self.assertRaises(CapsuleError):
            self.tc.seal("bad bool", "silence", silence_days=True)
        with self.assertRaises(CapsuleError):
            self.tc.seal("bad float", "silence", silence_days=3.5)
        res = self.tc.seal("nanos", "date", release_date="2027-01-01T00:00:00.123456789Z")
        self.assertEqual(res["condition"]["date"], "2027-01-01T00:00:00+00:00")

    def test_corrupt_store_refused(self):
        (self.root / "store.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(CapsuleError):
            self.tc.status()


class TestCryptoSealAndMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clock = FakeClock()

    def tearDown(self):
        self.tmp.cleanup()

    def test_passphrase_mode_roundtrip_and_isolation(self):
        tc = TimeCapsule(self.root, now_fn=self.clock)
        tc.seal(
            "top secret passphrase body",
            "manual",
            grace_days=0,
            passphrase="correct horse battery staple",
        )
        raw = (self.root / "store.json").read_text(encoding="utf-8")
        self.assertNotIn("top secret passphrase body", raw)
        self.assertNotIn("correct horse battery staple", raw)

        # Wrong passphrase rejected
        with self.assertRaises(CapsuleError):
            tc.open_capsule("cap-0001", passphrase="wrong pass")

        # Read-only inspect after open reports requires_passphrase=True without passphrase
        # First open with correct passphrase
        opened = tc.open_capsule("cap-0001", passphrase="correct horse battery staple")
        self.assertEqual(opened["content"], "top secret passphrase body")

        insp_locked = tc.inspect_capsule("cap-0001")
        self.assertTrue(insp_locked["requires_passphrase"])
        self.assertIsNone(insp_locked["content"])

        insp_unlocked = tc.inspect_capsule("cap-0001", passphrase="correct horse battery staple")
        self.assertFalse(insp_unlocked["requires_passphrase"])
        self.assertEqual(insp_unlocked["content"], "top secret passphrase body")

    def test_aad_tampering_and_ciphertext_flip_rejected(self):
        tc = TimeCapsule(self.root, now_fn=self.clock)
        future = (self.clock.now + timedelta(days=30)).isoformat()
        tc.seal("do not tamper", "date", release_date=future, grace_days=0)

        # Attacker edits release_date in store.json to the past
        store_path = self.root / "store.json"
        data = json.loads(store_path.read_text(encoding="utf-8"))
        data["capsules"][0]["condition"]["date"] = (self.clock.now - timedelta(days=1)).isoformat()
        store_path.write_text(json.dumps(data), encoding="utf-8")

        # Opening must fail MAC authentication because condition is bound into AAD
        with self.assertRaises(CapsuleError) as ctx:
            tc.open_capsule("cap-0001")
        msg = str(ctx.exception).lower()
        # defence in depth: the store-level MAC (F1) fires before the per-capsule AAD check
        self.assertTrue("authentication failed" in msg or "integrity check" in msg, msg)

    def test_env_master_key_support_and_validation(self):
        key_hex = "a" * 64
        tc = TimeCapsule(self.root, now_fn=self.clock, master_key_hex=key_hex)
        tc.seal("env keyed", "manual", grace_days=0)
        self.assertEqual(tc.status()["key_source"], "env")
        self.assertFalse((self.root / ".timecapsule.key").exists())
        self.assertEqual(tc.open_capsule("cap-0001")["content"], "env keyed")

        tc_bad = TimeCapsule(self.root, now_fn=self.clock, master_key_hex="not-hex")
        with self.assertRaises(CapsuleError):
            tc_bad.seal("fail", "manual")

    def test_v1_to_v2_migration_and_backup(self):
        v1 = {
            "version": 1,
            "next_id": 2,
            "last_activity_at": self.clock.now.isoformat(timespec="seconds"),
            "capsules": [
                {
                    "id": "cap-0001",
                    "label": "Legacy",
                    "sealed_by": "alice",
                    "sealed_at": self.clock.now.isoformat(timespec="seconds"),
                    "condition": {"type": "manual"},
                    "grace_days": 0,
                    "delete_days": 7,
                    "status": "sealed",
                    "message": "plain v1 message",
                    "grace_started_at": None,
                    "grace_ends_at": None,
                    "pending_deletion_at": None,
                    "delete_after": None,
                    "opened_at": None,
                }
            ],
            "deletions": [],
        }
        (self.root / "store.json").write_text(json.dumps(v1), encoding="utf-8")

        tc = TimeCapsule(self.root, now_fn=self.clock)
        mig = tc.migrate()
        self.assertTrue(mig["migrated"])
        self.assertEqual(mig["version"], STORE_VERSION)
        self.assertTrue((self.root / "store.json.v1.bak").exists())

        raw_v2 = (self.root / "store.json").read_text(encoding="utf-8")
        self.assertNotIn("plain v1 message", raw_v2)

        opened = tc.open_capsule("cap-0001", author="alice")
        self.assertEqual(opened["content"], "plain v1 message")


class TestClockGuardSearchAttachmentsExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clock = FakeClock()
        self.tc = TimeCapsule(self.root, now_fn=self.clock, strict_clock_guard=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_strict_clock_guard_holds_release_until_acknowledged(self):
        release = (self.clock.now + timedelta(days=2)).isoformat()
        self.tc.seal("time gated", "date", release_date=release, grace_days=0)

        # Jump forward 1 day to establish high-water mark
        self.clock.advance(days=1)
        self.tc.status()

        # Roll clock back 2 hours (> 5 min tolerance) -> guard activates
        self.clock.advance(hours=-2)
        st = self.tc.status()
        self.assertTrue(st["clock"]["guard_active"])
        self.assertEqual(st["clock"]["rollbacks_detected"], 1)

        # Even if clock now advances past release date, hold remains active!
        self.clock.advance(days=5)
        self.assertEqual(self.tc.list_capsules()["capsules"][0]["status"], "sealed")
        with self.assertRaises(CapsuleError) as ctx:
            self.tc.open_capsule("cap-0001")
        self.assertTrue(ctx.exception.details.get("clock_guard_active"))

        # Operator acknowledges -> hold clears and capsule opens
        ack = self.tc.acknowledge_clock_rollback()
        self.assertTrue(ack["was_active"])
        self.assertFalse(ack["clock_guard_active"])
        opened = self.tc.open_capsule("cap-0001")
        self.assertEqual(opened["content"], "time gated")

    def test_attachments_encrypted_and_symlink_rejected(self):
        sample = self.root / "note.txt"
        sample.write_text("attached bytes", encoding="utf-8")
        link = self.root / "link.txt"
        os.symlink(sample, link)

        with self.assertRaises(CapsuleError):
            self.tc.seal("bad", "manual", attachments=[{"path": str(link)}])

        # Valid path + base64 attachment
        b64 = base64.b64encode(b"hello bin").decode("ascii")
        res = self.tc.seal(
            "with files",
            "manual",
            grace_days=0,
            attachments=[
                {"path": str(sample)},
                {"filename": "inline.bin", "content_b64": b64},
            ],
        )
        self.assertEqual(res["attachment_count"], 2)
        raw = (self.root / "store.json").read_text(encoding="utf-8")
        self.assertNotIn("attached bytes", raw)
        self.assertNotIn("inline.bin", raw)

        opened = self.tc.open_capsule("cap-0001")
        self.assertEqual(len(opened["attachments"]), 2)
        names = {a["filename"] for a in opened["attachments"]}
        self.assertEqual(names, {"note.txt", "inline.bin"})

        # Oversized attachment rejected
        too_big = base64.b64encode(b"x" * (ATTACHMENT_MAX_BYTES + 1)).decode("ascii")
        with self.assertRaises(CapsuleError):
            self.tc.seal("too big", "manual", attachments=[{"filename": "big.bin", "content_b64": too_big}])

    def test_open_only_search_no_oracle_leak(self):
        self.tc.seal("hidden needle alpha", "manual", grace_days=3, label="SealedOne")
        self.tc.seal("visible needle alpha", "manual", grace_days=0, label="OpenOne")
        self.tc.seal("passphrase needle alpha", "manual", grace_days=0, passphrase="pw", label="PassOpen")
        self.tc.open_capsule("cap-0002")
        self.tc.open_capsule("cap-0003", passphrase="pw")

        res = self.tc.search_open("needle")
        ids = [m["id"] for m in res["matches"]]
        self.assertEqual(ids, ["cap-0002"])
        self.assertEqual(res["passphrase_open_skipped"], 1)

    def test_export_import_checksum_and_sealed_refusal(self):
        self.tc.seal("still sealed", "manual", grace_days=3)
        self.tc.seal("ready to export", "manual", grace_days=0, tags=["archive"])
        self.tc.open_capsule("cap-0002")

        with self.assertRaises(CapsuleError):
            self.tc.export_open("cap-0001")

        exp = self.tc.export_open("cap-0002")
        bundle = exp["bundle"]
        self.assertEqual(bundle["format"], EXPORT_FORMAT)
        self.assertEqual(bundle["count"], 1)

        # Tampered checksum rejected
        bad = json.loads(json.dumps(bundle))
        bad["capsules"][0]["message"] = "tampered"
        with self.assertRaises(CapsuleError):
            self.tc.import_capsules(bad)

        # Valid import into a fresh store gets fresh ID cap-0001
        with tempfile.TemporaryDirectory() as dst:
            tc2 = TimeCapsule(dst, now_fn=self.clock)
            imp = tc2.import_capsules(bundle)
            self.assertEqual(imp["imported_ids"], ["cap-0001"])
            self.assertEqual(tc2.open_capsule("cap-0001")["content"], "ready to export")

    def test_concurrent_seals_under_file_lock(self):
        errors = []
        created_ids = []
        lock = threading.Lock()

        def worker(i: int):
            try:
                tc_local = TimeCapsule(self.root, now_fn=self.clock)
                r = tc_local.seal(f"msg-{i}", "manual")
                with lock:
                    created_ids.append(r["id"])
            except Exception as exc:
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(set(created_ids)), 8)
        self.assertEqual(self.tc.status()["total_capsules"], 8)


class TestPluginRegistrationAndTools(unittest.TestCase):
    def test_register_matches_manifest_and_slash_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Import plugin package cleanly via sys.modules parent
            parent = str(ROOT_DIR.parent)
            if parent not in sys.path:
                sys.path.insert(0, parent)
            pkg = importlib.import_module(ROOT_DIR.name)

            registered_tools = []
            registered_cmds = {}

            class DummyCtx:
                plugin_config = {"timecapsule_root": tmp, "strict_clock_guard": True}

                def get_config(self, key, default=None):
                    return self.plugin_config.get(key, default)

                def register_tool(self, name, **kwargs):
                    registered_tools.append((name, kwargs))

                def register_command(self, name, handler, **kwargs):
                    registered_cmds[name] = handler

            pkg.register(DummyCtx())
            tool_names = [n for n, _ in registered_tools]
            self.assertEqual(len(tool_names), 10)
            self.assertIn("timecapsule_search", tool_names)
            self.assertIn("timecapsule_export", tool_names)
            self.assertIn("timecapsule_import", tool_names)
            self.assertIn("timecapsule", registered_cmds)

            # Every handler returns valid JSON
            handlers = {n: kw["handler"] for n, kw in registered_tools}
            res = json.loads(handlers["timecapsule_seal"]({
                "message": "from tool",
                "release_condition": "manual",
                "grace_days": 0,
            }))
            self.assertTrue(res["sealed"])
            opened = json.loads(handlers["timecapsule_open"]({"capsule_id": "cap-0001"}))
            self.assertEqual(opened["content"], "from tool")

            # Slash command works
            out = registered_cmds["timecapsule"]("status")
            self.assertIn("Time Capsule Vault", out)
            self.assertIn(ALG_ID, out)


if __name__ == "__main__":
    unittest.main()
