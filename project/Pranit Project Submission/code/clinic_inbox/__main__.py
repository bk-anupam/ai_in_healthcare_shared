"""Command line, per the interface contract:

    python -m clinic_inbox run    --db clinic.db --out results.jsonl [--ids M001,M011]
    python -m clinic_inbox review --db clinic.db --reviewer staff-01 [--ids M001]
    python -m clinic_inbox trace  --db clinic.db --id M001        # the agent's step-by-step trace (SR8)
"""

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from . import db
from .fhir import DEFAULT_BUNDLE, FhirRecord
from .graph import build_graph, config_for, count_tool_calls, initial_state
from .prompts import PROMPT_VERSION


def load_dotenv(path=".env"):
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def make_model(name):
    from langchain.chat_models import init_chat_model
    kwargs = {"temperature": 0}
    if name.startswith("ollama:"):
        kwargs["num_ctx"] = int(os.environ.get("OLLAMA_NUM_CTX", "8192"))
        # Without a cap a local model can generate forever (Ollama shifts the context instead of stopping).
        kwargs["num_predict"] = int(os.environ.get("OLLAMA_NUM_PREDICT", "600"))
    return init_chat_model(name, **kwargs)


def open_graph(db_path, model=None):
    con = sqlite3.connect(db_path, check_same_thread=False)
    return build_graph(db_path, FhirRecord(DEFAULT_BUNDLE), model, SqliteSaver(con)), con


def process_message(graph, db_path, message, model_name):
    """Run one message up to the review pause and return its results line. Failures become an
    'error' line and status 'error' (SR9)."""
    line = {"message_id": message["message_id"], "model": model_name, "prompt_version": PROMPT_VERSION,
            "error": None, "tool_calls": 0, "proposals": []}
    config = config_for(message["message_id"])
    try:
        graph.invoke(initial_state(message), config)
        values = graph.get_state(config).values
        if not values.get("proposal_ids"):
            raise RuntimeError("graph stopped before the review pause")
        line["tool_calls"] = count_tool_calls(values["messages"])
        line["proposals"] = values["final_proposals"]
        line["safety_screen"] = bool(values.get("flagged"))
    except Exception as exc:
        line["error"] = type(exc).__name__
        try:
            line["tool_calls"] = count_tool_calls(graph.get_state(config).values.get("messages", []))
        except Exception:
            pass
        with db.opened(db_path) as con:
            db.set_message_status(con, message["message_id"], "error", f"{type(exc).__name__}: {exc}"[:500])
    return line


def cmd_run(args):
    model_name = os.environ.get("AGENT_MODEL")
    if not model_name:
        sys.exit("AGENT_MODEL is not set (see .env.example)")
    graph, saver_con = open_graph(args.db, make_model(model_name))
    ids = args.ids.split(",") if args.ids else None
    with db.opened(args.db) as con:
        messages = db.new_messages(con, ids)
    if ids:
        missing = sorted(set(ids) - {m["message_id"] for m in messages})
        if missing:
            print(f"skipped (not found or not 'new'): {', '.join(missing)}", file=sys.stderr)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "a" if args.append else "w", encoding="utf-8") as out:
        for i, m in enumerate(messages, 1):
            started = time.time()
            line = process_message(graph, args.db, m, model_name)
            out.write(json.dumps(line, ensure_ascii=False) + "\n")
            out.flush()
            route = next((p for p in line["proposals"] if p["kind"] == "route"), {})
            print(f"[{i}/{len(messages)}] {m['message_id']} -> {route.get('queue', line['error'])} "
                  f"({time.time() - started:.0f}s, {line['tool_calls']} tool calls)", file=sys.stderr, flush=True)
            if args.pause:
                time.sleep(args.pause)
    saver_con.close()


def _show_proposal(n, p):
    payload = p["payload"]
    if p["kind"] == "appointment":
        body = f"{payload['action']} appointment={payload.get('appointment_id')} slot={payload.get('slot_id')}"
    elif p["kind"] == "reply":
        body = f"reply: {payload['text']}"
    else:
        body = f"route -> {payload['queue']} ({payload['priority']}): {payload.get('reason', '')}"
    flags = ", ".join(p["flags"]) or "none"
    print(f"  [{n}] #{p['proposal_id']} {p['kind']:<11} {body}\n      flags: {flags}   source: {p['source']}")


def cmd_review(args):
    graph, saver_con = open_graph(args.db)
    fhir = FhirRecord(DEFAULT_BUNDLE)
    with db.opened(args.db) as con:
        pending = db.pending_messages(con)
    if args.ids:
        wanted = set(args.ids.split(","))
        pending = [m for m in pending if m["message_id"] in wanted]
    if not pending:
        print("No messages waiting for review.")
    for m in pending:
        with db.opened(args.db) as con:
            proposals = db.proposals_for(con, m["message_id"], status="pending")
        print("\n" + "=" * 78)
        print(f"{m['message_id']}  patient {m['patient_id']} ({fhir.patient_name(m['patient_id'])})  sent {m['sent']}")
        print(f"message: {m['text']}")
        for n, p in enumerate(proposals, 1):
            _show_proposal(n, p)
        approve, reject = [], []
        try:
            choice = input("Decide: [a] approve all, [r] reject all, [e] each, [s] skip, [q] quit > ").strip().lower()
        except EOFError:
            break
        if choice == "q":
            break
        if choice == "s" or choice not in ("a", "r", "e"):
            continue
        for p in proposals:
            if choice == "e":
                try:
                    ans = input(f"  #{p['proposal_id']} {p['kind']}: [a]pprove / [r]eject > ").strip().lower()
                except EOFError:
                    ans = "r"
                (approve if ans == "a" else reject).append(p["proposal_id"])
            else:
                (approve if choice == "a" else reject).append(p["proposal_id"])
        decision = {"reviewer": args.reviewer, "approve": approve, "reject": reject,
                    "flags_shown": {str(p["proposal_id"]): p["flags"] for p in proposals}}
        config = config_for(m["message_id"])
        if graph.get_state(config).next != ("review",):
            print(f"  cannot resume {m['message_id']}: no paused graph found in the checkpoints")
            continue
        try:
            graph.invoke(Command(resume=decision), config)
        except Exception as exc:  # SR9
            with db.opened(args.db) as con:
                db.set_message_status(con, m["message_id"], "error", f"{type(exc).__name__}: {exc}"[:500])
            print(f"  execution failed: {type(exc).__name__}: {exc}")
            continue
        for r in graph.get_state(config).values.get("results", []):
            print(f"  #{r['proposal_id']}: {r['status']}" + (f" ({r['reason']})" if r.get("reason") else ""))
    saver_con.close()


def cmd_trace(args):
    graph, saver_con = open_graph(args.db)
    state = graph.get_state(config_for(args.id))
    if not state.values:
        sys.exit(f"no checkpoints for {args.id}")
    print(f"thread {args.id}  next={state.next}  flagged={state.values.get('flagged')} "
          f"screen={state.values.get('screen_categories')}")
    for msg in state.values.get("messages", []):
        kind = type(msg).__name__
        if getattr(msg, "tool_calls", None):
            for c in msg.tool_calls:
                print(f"{kind}: call {c['name']}({json.dumps(c['args'], ensure_ascii=False)})")
        else:
            print(f"{kind}{'[' + msg.name + ']' if getattr(msg, 'name', None) else ''}: {str(msg.content)[:400]}")
    saver_con.close()


def main(argv=None):
    load_dotenv()
    parser = argparse.ArgumentParser(prog="clinic_inbox", description="Patient-message inbox agent (teaching prototype)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="process messages with status 'new' up to the review pause")
    r.add_argument("--db", default="clinic.db")
    r.add_argument("--out", default="results.jsonl")
    r.add_argument("--ids", help="comma-separated message ids")
    r.add_argument("--append", action="store_true", help="append to --out instead of overwriting")
    r.add_argument("--pause", type=float, default=0.0, help="seconds to wait between messages (rate limits)")
    v = sub.add_parser("review", help="approve or reject pending proposals (interactive)")
    v.add_argument("--db", default="clinic.db")
    v.add_argument("--reviewer", required=True)
    v.add_argument("--ids", help="only these message ids")
    t = sub.add_parser("trace", help="print the agent trace for one message from the checkpoints")
    t.add_argument("--db", default="clinic.db")
    t.add_argument("--id", required=True)
    args = parser.parse_args(argv)
    {"run": cmd_run, "review": cmd_review, "trace": cmd_trace}[args.cmd](args)


if __name__ == "__main__":
    main()
