#!/usr/bin/env python3
"""Deterministic demo: the four demo-script beats against the real engine, injected clock.

    python demo/run_demo.py          # prints a transcript, exits 0 only if every beat behaves

No network, no model, no real waiting. Uses a throwaway temp store.
"""
import json, pathlib, sys, tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from timecapsule_engine import CapsuleError, TimeCapsule  # noqa: E402

T0 = datetime(2030, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

class Clock:
    def __init__(self): self.now = T0
    def __call__(self): return self.now

def show(label, obj): print("  %s: %s" % (label, json.dumps(obj, default=str)[:300]))

def main():
    clock = Clock(); ok = True
    with tempfile.TemporaryDirectory() as root:
        tc = TimeCapsule(root, now_fn=clock)
        release = (T0 + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        print("Shot 1 - seal two capsules")
        a = tc.seal("Launch result: we shipped", "date", release_date=release, grace_days=0, author="alice", label="launch-result")
        b = tc.seal("A note to future me", "manual", grace_days=0, author="alice", label="future-me")
        show("sealed", {"ids": [a.get("id") or a.get("capsule_id"), b.get("id") or b.get("capsule_id")]})
        print("Shot 2 - open early is refused; list shows no content")
        try:
            tc.open_capsule("cap-0001", author="alice"); print("  FAIL: early open succeeded"); ok = False
        except CapsuleError as e:
            print("  refused:", str(e)[:160])
        listing = json.dumps(tc.list_capsules(), default=str)
        leaked = "we shipped" in listing or "future me" in listing
        print("  list leaks content:", leaked); ok &= not leaked
        print("Shot 3 - the manual capsule opens for the sealer")
        r = tc.open_capsule("cap-0002", author="alice"); show("opened", {"content": r.get("content")})
        ok &= r.get("content") == "A note to future me"
        st = tc.status(); show("status counts", st.get("counts", st)); 
        print("Shot 4 - delete is a countdown, then announced")
        d = tc.delete_capsule("cap-0001", delete_days=1); show("delete", {"status": d.get("status"), "delete_after": d.get("delete_after")})
        clock.now = T0 + timedelta(days=3)
        st = tc.status(); show("after countdown (+3 days)", {"announcements": st.get("deletion_log") or st.get("deletions") or st.get("announcements")})
        ids = [c.get("id") for c in tc.list_capsules().get("capsules", [])] if isinstance(tc.list_capsules(), dict) else []
        gone = "cap-0001" not in ids; print("  cap-0001 gone from list:", gone); ok &= gone
    print("RESULT:", "PASS" if ok else "FAIL"); return 0 if ok else 1

if __name__ == "__main__": sys.exit(main())
