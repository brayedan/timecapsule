# Demo script — hermes-timecapsule (< 90 s)

**Setup (before recording):** plugin installed and enabled in your Hermes install
(`hermes plugins enable timecapsule`). If a one-shot session does not see the tools, run
`hermes plugins disable timecapsule` then `hermes plugins enable timecapsule` first — the
gateway can drop toolsets between sessions and `-t` goes stale. Use any tool-calling model
you have configured. One-shot sessions: `hermes -z "..." -t timecapsule`.

No live clock is needed for a recording: `python demo/run_demo.py` replays the same four
beats deterministically with an injected clock and prints the transcript, so you can show
the real behaviour (including time passing) without waiting days.

## Shot 1 — Seal it (0–25 s)

Narration: "A message for later. I seal one to open on a date, and a second one that only I
can release."

```
hermes -z "Seal a capsule with message 'Launch result: we shipped' with release_condition date, release_date <a date 2 days from now, ISO 8601 UTC>, grace_days 0, label 'launch-result', author alice. Then seal a second capsule with message 'A note to future me' with release_condition manual, grace_days 0, author alice, label 'future-me'. Report both capsule ids." -t timecapsule
```

Expected: `cap-0001` sealed (date), `cap-0002` sealed (manual). Neither call shows the content back.

## Shot 2 — Try to open early: refused (25–50 s)

Narration: "It is not time. The plugin refuses — and says exactly why."

```
hermes -z "Open cap-0001. Then list the capsules and show me the metadata only." -t timecapsule
```

Expected: open refuses ("sealed until <the date>"). The list shows id, label, condition,
status — and no content anywhere on screen.

## Shot 3 — Release and open (50–75 s)

Narration: "The manual capsule is mine to release. I open it — and there is the message, only now."

```
hermes -z "Open cap-0002 as author alice. Then show the store status." -t timecapsule
```

Expected: `{"ok": true, "content": "A note to future me", ...}` and status counts
`open: 1, sealed: 1`.

## Shot 4 — Delete is slow and announced (75–89 s)

Narration: "Deletion is not a wipe. It counts down — and when it ends, the deletion is announced
forever."

```
hermes -z "Delete cap-0001 with delete_days 1. Show the status, and confirm it is pending-deletion, not gone." -t timecapsule
```

Expected: `status: pending-deletion`, a `delete_after` one day out, and a note that the capsule
can be restored within 1 day or it is deleted and announced. A real 24-hour wait is not
demoable in 90 s: `python demo/run_demo.py` advances an injected clock past the countdown and
prints the permanent deletion announcement — the honest evidence for that beat (the unit test
`test_delete_countdown_expiry_announces` covers it too).

## What this proves

1. Seal works (two conditions, two capsules).
2. Sealed means sealed — early open is refused with the reason.
3. List shows metadata only, never content.
4. Release works — a manual capsule opens for the sealer and returns the content.
5. Deletion is a countdown, not an instant, and the announcement is exercised end to end.

## Dashboard check (separate from the 90 s)

Open the **Time Capsule** tab (`/timecapsule`): the date capsule shows metadata only — label,
status, condition, countdown — and no content, no Release button; the opened capsule shows its
content in the detail view; sealing from the form adds a row; the header states the seal is
access control, not cryptography.
