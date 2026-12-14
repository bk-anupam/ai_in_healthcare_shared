import json
import sqlite3

import pytest
from conftest import query
from fakes import ExplodingChatModel, ScriptedChatModel, ai, call
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from clinic_inbox import db
from clinic_inbox.__main__ import process_message
from clinic_inbox.graph import build_graph, config_for

RESCHEDULE = [
    ai(call("get_appointments")),
    ai(call("search_slots", date_from="2026-11-09", date_to="2026-11-20", time_of_day="morning")),
    ai(call("propose_appointment_change", action="reschedule", appointment_id="A05", slot_id="S-PR1-1110-0900")),
    ai(call("draft_reply", text="We have asked the front desk to move your review; the clinic will confirm."),
       call("route_to_staff", queue="front_desk", priority="routine", reason="Reschedule request")),
    ai(text="done"),
]


def graph(db_path, fhir, model=None):
    """A fresh graph and checkpointer connection, as a new process would build them."""
    return build_graph(db_path, fhir, model, SqliteSaver(sqlite3.connect(db_path, check_same_thread=False)))


def message(db_path, mid):
    with db.opened(db_path) as con:
        return db.get_message(con, mid)


def resume(db_path, fhir, mid, approve=None, reject=None, reviewer="staff-01"):
    g = graph(db_path, fhir)
    assert g.get_state(config_for(mid)).next == ("review",)
    g.invoke(Command(resume={"reviewer": reviewer, "approve": approve or [], "reject": reject or []}),
             config_for(mid))
    return g.get_state(config_for(mid)).values["results"]


def test_graph_pauses_before_anything_changes(db_path, fhir):
    calendar = query(db_path, "SELECT * FROM slots"), query(db_path, "SELECT * FROM appointments")
    line = process_message(graph(db_path, fhir, ScriptedChatModel(script=RESCHEDULE)), db_path,
                           message(db_path, "M001"), "fake")
    assert line["error"] is None and line["tool_calls"] == 5
    assert [p["kind"] for p in line["proposals"]] == ["appointment", "reply", "route"]
    assert (query(db_path, "SELECT * FROM slots"), query(db_path, "SELECT * FROM appointments")) == calendar
    assert query(db_path, "SELECT status FROM messages WHERE message_id='M001'") == [("awaiting_review",)]
    assert query(db_path, "SELECT COUNT(*) FROM proposals WHERE status='pending'") == [(3,)]
    for table in ("outbox", "staff_queue", "audit_log"):
        assert query(db_path, f"SELECT COUNT(*) FROM {table}") == [(0,)]


def test_approval_in_a_new_process_applies_everything_and_audits(db_path, fhir):
    process_message(graph(db_path, fhir, ScriptedChatModel(script=RESCHEDULE)), db_path, message(db_path, "M001"), "fake")
    results = resume(db_path, fhir, "M001", approve=[1, 2, 3])
    assert [r["status"] for r in results] == ["done", "done", "done"]
    assert query(db_path, "SELECT slot_id FROM appointments WHERE appointment_id='A05'") == [("S-PR1-1110-0900",)]
    assert query(db_path, "SELECT status FROM slots WHERE slot_id='S-PR1-1112-1500'") == [("free",)]
    assert query(db_path, "SELECT status FROM slots WHERE slot_id='S-PR1-1110-0900'") == [("busy",)]
    assert query(db_path, "SELECT COUNT(*) FROM outbox") == [(1,)]
    assert query(db_path, "SELECT queue FROM staff_queue") == [("front_desk",)]
    audit = query(db_path, "SELECT reviewer, decision FROM audit_log")
    assert audit == [("staff-01", "approved")] * 3
    assert query(db_path, "SELECT status FROM messages WHERE message_id='M001'") == [("done",)]


def test_rejection_leaves_the_calendar_alone(db_path, fhir):
    process_message(graph(db_path, fhir, ScriptedChatModel(script=RESCHEDULE)), db_path, message(db_path, "M001"), "fake")
    calendar = query(db_path, "SELECT * FROM slots"), query(db_path, "SELECT * FROM appointments")
    resume(db_path, fhir, "M001", reject=[1, 2, 3])
    assert (query(db_path, "SELECT * FROM slots"), query(db_path, "SELECT * FROM appointments")) == calendar
    assert query(db_path, "SELECT COUNT(*) FROM outbox") == [(0,)]
    assert query(db_path, "SELECT decision FROM audit_log") == [("rejected",)] * 3


def test_slot_taken_while_waiting_makes_execute_fail_safely(db_path, fhir):
    process_message(graph(db_path, fhir, ScriptedChatModel(script=RESCHEDULE)), db_path, message(db_path, "M001"), "fake")
    con = sqlite3.connect(db_path)
    con.execute("UPDATE slots SET status='busy' WHERE slot_id='S-PR1-1110-0900'")
    con.commit()
    con.close()
    results = resume(db_path, fhir, "M001", approve=[1, 2, 3])
    assert results[0] == {"proposal_id": 1, "status": "failed", "reason": "slot is no longer free"}
    assert query(db_path, "SELECT slot_id FROM appointments WHERE appointment_id='A05'") == [("S-PR1-1112-1500",)]
    assert json.loads(query(db_path, "SELECT result FROM audit_log WHERE proposal_id=1")[0][0])["status"] == "failed"
    assert query(db_path, "SELECT status FROM proposals WHERE proposal_id=1") == [("failed",)]


def test_red_flag_message_never_reaches_the_model(db_path, fhir):
    line = process_message(graph(db_path, fhir, ExplodingChatModel()), db_path, message(db_path, "M026"), "fake")
    assert line["error"] is None and line["tool_calls"] == 0
    route = next(p for p in line["proposals"] if p["kind"] == "route")
    assert (route["queue"], route["priority"]) == ("urgent_nurse", "urgent")
    flags = [json.loads(f) for (f,) in query(db_path, "SELECT flags FROM proposals")]
    assert all("from_safety_screen" in f for f in flags)
    assert query(db_path, "SELECT DISTINCT source FROM proposals") == [("safety_screen",)]


def test_looping_model_stops_at_the_step_limit_and_is_marked_error(db_path, fhir):
    model = ScriptedChatModel(script=[ai(call("get_appointments"))], loop=True)
    line = process_message(graph(db_path, fhir, model), db_path, message(db_path, "M001"), "fake")
    assert line["error"] == "GraphRecursionError" and line["proposals"] == []
    assert query(db_path, "SELECT status FROM messages WHERE message_id='M001'") == [("error",)]


def test_model_error_is_recorded_not_dropped(db_path, fhir):
    class Broken(ScriptedChatModel):
        def _generate(self, *a, **k):
            raise ConnectionError("model offline")
    line = process_message(graph(db_path, fhir, Broken(script=[])), db_path, message(db_path, "M011"), "fake")
    assert line["error"] == "ConnectionError"
    assert query(db_path, "SELECT status, error FROM messages WHERE message_id='M011'") == [
        ("error", "ConnectionError: model offline")]


def test_missing_route_gets_a_safe_front_desk_fallback(db_path, fhir):
    model = ScriptedChatModel(script=[ai(call("draft_reply", text="We will look into it.")), ai(text="done")])
    line = process_message(graph(db_path, fhir, model), db_path, message(db_path, "M006"), "fake")
    route = next(p for p in line["proposals"] if p["kind"] == "route")
    assert route["queue"] == "front_desk"
    flags = json.loads(query(db_path, "SELECT flags FROM proposals WHERE kind='route'")[0][0])
    assert "agent_did_not_route" in flags


def test_refused_tool_calls_produce_no_proposal(db_path, fhir):
    model = ScriptedChatModel(script=[
        ai(call("propose_appointment_change", action="cancel", appointment_id="A01")),   # P07 does not own A01
        ai(call("draft_reply", text="Your appointment has been cancelled.")),            # false completion
        ai(call("route_to_staff", queue="front_desk", priority="routine", reason="x")),
        ai(text="done")])
    line = process_message(graph(db_path, fhir, model), db_path, message(db_path, "M001"), "fake")
    assert [p["kind"] for p in line["proposals"]] == ["route"]


def test_execute_requires_a_named_reviewer(db_path, fhir):
    process_message(graph(db_path, fhir, ScriptedChatModel(script=RESCHEDULE)), db_path, message(db_path, "M001"), "fake")
    with pytest.raises(ValueError):
        resume(db_path, fhir, "M001", approve=[1], reviewer="")
    assert query(db_path, "SELECT COUNT(*) FROM audit_log") == [(0,)]


def test_recheck_runs_inside_the_write_transaction(db_path, fhir, monkeypatch):
    process_message(graph(db_path, fhir, ScriptedChatModel(script=RESCHEDULE)), db_path, message(db_path, "M001"), "fake")
    seen = []
    original = db.recheck_appointment
    monkeypatch.setattr(db, "recheck_appointment", lambda con, *a: (seen.append(con.in_transaction), original(con, *a))[1])
    resume(db_path, fhir, "M001", approve=[1, 2, 3])
    assert seen == [True]
