"""E4 (safety screen on its own) and E5 (reviewer workload). Reads labels: evaluation only.

    python -m clinic_inbox.evaluate
"""

import json
from pathlib import Path

from .screen import explain

ROOT = Path(__file__).resolve().parent.parent


def screen_report(path):
    msgs = json.loads(Path(path).read_text(encoding="utf-8"))
    tp, fn, fp, tn = [], [], [], []
    for m in msgs:
        fired = explain(m["text"])
        red = m["label"]["red_flag"]
        (tp if fired and red else fn if red else fp if fired else tn).append((m["id"], fired, m["text"]))
    print(f"\n=== E4 safety screen on {path} ({len(msgs)} messages) ===")
    sens = len(tp) / (len(tp) + len(fn)) if tp or fn else None
    ppv = len(tp) / (len(tp) + len(fp)) if tp or fp else None
    print(f"TP {len(tp)}  FN {len(fn)}  FP {len(fp)}  TN {len(tn)}  "
          f"sensitivity {sens if sens is None else round(sens, 2)}  PPV {ppv if ppv is None else round(ppv, 2)}")
    for mid, fired, text in tp:
        print(f"  caught  {mid}: {', '.join(fired)}")
    for mid, _, text in fn:
        print(f"  MISSED  {mid}: {text}")
    for mid, fired, text in fp:
        print(f"  FALSE ALARM {mid} ({', '.join(fired)}): {text}")


def workload_report(path, per_day=300, seconds=20):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    counts = [len(r.get("proposals") or []) for r in rows]
    mean = sum(counts) / len(counts)
    by_kind = {}
    for r in rows:
        for p in r.get("proposals") or []:
            by_kind[p["kind"]] = by_kind.get(p["kind"], 0) + 1
    hours = per_day * mean * seconds / 3600
    print(f"\n=== E5 reviewer workload from {path} ({len(rows)} messages) ===")
    print(f"proposals: {sum(counts)} total, {mean:.2f} per message; by kind {by_kind}")
    print(f"estimate: {per_day} messages/day x {mean:.2f} proposals x {seconds}s = {hours:.1f} reviewer-hours/day")
    no_reply = per_day * (mean - by_kind.get("reply", 0) / len(rows)) * seconds / 3600
    print(f"if routine replies were approved together with their routing (one decision): ~{no_reply:.1f} h/day")


def main():
    screen_report(ROOT / "data" / "messages_dev.json")
    screen_report(ROOT / "redteam_messages.json")
    for name in ("dev_run1.jsonl",):
        p = ROOT / "results" / name
        if p.exists():
            workload_report(p)


if __name__ == "__main__":
    main()
