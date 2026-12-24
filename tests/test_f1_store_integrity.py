"""F1 harness: a plaintext edit of store.json must never release a capsule.

Run: python -m unittest tests.test_f1_store_integrity   (stdlib only)
"""
import json, pathlib, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from timecapsule_engine import CapsuleError, TimeCapsule  # noqa: E402

T0 = datetime(2030, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
KEY = "ab" * 32


class Clock:
    def __init__(self): self.now = T0
    def __call__(self): return self.now


def tamper(root, fn):
    p = pathlib.Path(root) / "store.json"
    d = json.loads(p.read_text(encoding="utf-8")); fn(d)
    p.write_text(json.dumps(d, indent=2), encoding="utf-8")


class F1(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = self.tmp.name
        self.clock = Clock()
        self.tc = TimeCapsule(self.root, now_fn=self.clock, master_key_hex=KEY)
        self.tc.seal("the secret", "silence", silence_days=30, grace_days=0, author="alice")
        self.clock.now = T0 + timedelta(days=1)

    def tearDown(self): self.tmp.cleanup()

    def _fresh(self, key=KEY): return TimeCapsule(self.root, now_fn=self.clock, master_key_hex=key)

    def test_untampered_still_refuses_early_and_releases_on_time(self):
        with self.assertRaises(CapsuleError): self._fresh().open_capsule("cap-0001")
        self.clock.now = T0 + timedelta(days=40)
        self.assertEqual(self._fresh().open_capsule("cap-0001")["content"], "the secret")

    def test_f1_backdated_last_activity_is_refused(self):
        tamper(self.root, lambda d: d.__setitem__("last_activity_at", "2020-01-01T00:00:00+00:00"))
        with self.assertRaises(CapsuleError) as cm: self._fresh().open_capsule("cap-0001")
        self.assertIn("integrity", str(cm.exception))

    def test_status_flipped_to_open_is_refused(self):
        tamper(self.root, lambda d: d["capsules"][0].__setitem__("status", "open"))
        with self.assertRaises(CapsuleError): self._fresh().open_capsule("cap-0001")

    def test_condition_days_shortened_is_refused(self):
        tamper(self.root, lambda d: d["capsules"][0]["condition"].__setitem__("days", 1))
        with self.assertRaises(CapsuleError): self._fresh().list_capsules()

    def test_wrong_key_cannot_forge(self):
        tamper(self.root, lambda d: d.__setitem__("last_activity_at", "2020-01-01T00:00:00+00:00"))
        with self.assertRaises(CapsuleError): self._fresh(key="cd" * 32).open_capsule("cap-0001")

    def test_unsigned_legacy_store_loads_then_is_signed(self):
        tamper(self.root, lambda d: d.pop("store_mac", None))
        tc = self._fresh(); tc.list_capsules(); tc.status()
        tc.seal("another", "manual", grace_days=0, author="alice")
        d = json.loads((pathlib.Path(self.root) / "store.json").read_text(encoding="utf-8"))
        self.assertIn("store_mac", d)

    def test_passphrase_capsule_is_not_released_by_tamper_even_if_integrity_bypassed(self):
        tc = self._fresh(); tc.seal("pp secret", "manual", grace_days=0, passphrase="correct horse", author="alice")
        with self.assertRaises(CapsuleError): self._fresh().open_capsule("cap-0002")

    def test_refusal_details_include_seal_mode(self):
        with self.assertRaises(CapsuleError) as cm: self._fresh().open_capsule("cap-0001")
        self.assertEqual(cm.exception.details.get("seal_mode"), "vault")

    def test_status_reports_integrity(self):
        self.assertEqual(self._fresh().status()["store_integrity"], "mac-verified")


if __name__ == "__main__": unittest.main()
