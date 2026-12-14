"""The clinic database: calendar reads, proposals, and the writes made only by `execute`."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path):
    con = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def opened(db_path):
    con = connect(db_path)
    try:
        yield con
    finally:
        con.close()


# ---------- reads ----------

def get_message(con, message_id):
    row = con.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
    return dict(row) if row else None


def new_messages(con, ids=None):
    rows = con.execute("SELECT * FROM messages WHERE status = 'new' ORDER BY message_id").fetchall()
    rows = [dict(r) for r in rows]
    if ids:
        wanted = set(ids)
        rows = [r for r in rows if r["message_id"] in wanted]
    return rows


def patient_appointments(con, patient_id):
    rows = con.execute(
        "SELECT appointment_id, practitioner_id, slot_id, service, start, \"end\", status "
        "FROM appointments WHERE patient_id = ? ORDER BY start", (patient_id,)).fetchall()
    return [dict(r) for r in rows]


def get_appointment(con, appointment_id):
    row = con.execute("SELECT * FROM appointments WHERE appointment_id = ?", (appointment_id,)).fetchone()
    return dict(row) if row else None


def get_slot(con, slot_id):
    row = con.execute("SELECT * FROM slots WHERE slot_id = ?", (slot_id,)).fetchone()
    return dict(row) if row else None


def free_slots(con, date_from, date_to, time_of_day="any", practitioner_id=None, limit=12):
    sql = "SELECT slot_id, practitioner_id, start, \"end\" FROM slots WHERE status = 'free' " \
          "AND substr(start, 1, 10) BETWEEN ? AND ?"
    params = [date_from, date_to]
    if practitioner_id:
        sql += " AND practitioner_id = ?"
        params.append(practitioner_id)
    if time_of_day == "morning":
        sql += " AND substr(start, 12, 2) < '12'"
    elif time_of_day == "afternoon":
        sql += " AND substr(start, 12, 2) >= '12'"
    sql += " ORDER BY start LIMIT ?"
    params.append(limit)
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def pending_messages(con):
    rows = con.execute(
        "SELECT DISTINCT m.* FROM messages m JOIN proposals p USING (message_id) "
        "WHERE m.status = 'awaiting_review' AND p.status = 'pending' ORDER BY m.message_id").fetchall()
    return [dict(r) for r in rows]


def proposals_for(con, message_id, status=None):
    sql = "SELECT * FROM proposals WHERE message_id = ?"
    params = [message_id]
    if status:
        sql += " AND status = ?"
        params.append(status)
    rows = con.execute(sql + " ORDER BY proposal_id", params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = json.loads(d["payload"])
        d["flags"] = json.loads(d["flags"])
        out.append(d)
    return out


# ---------- writes ----------

def set_message_status(con, message_id, status, error=None):
    with con:
        con.execute("UPDATE messages SET status = ?, error = ? WHERE message_id = ?", (status, error, message_id))


def insert_proposals(con, message_id, patient_id, items):
    """items: (payload, source, flags). Inserted with the message status change in one transaction."""
    ids = []
    at = now_iso()
    with con:
        for payload, source, flags in items:
            cur = con.execute(
                "INSERT INTO proposals (message_id, patient_id, kind, payload, source, flags, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (message_id, patient_id, payload["kind"], json.dumps(payload), source, json.dumps(flags), at))
            ids.append(cur.lastrowid)
        con.execute("UPDATE messages SET status = 'awaiting_review', error = NULL WHERE message_id = ?",
                    (message_id,))
    return ids


def _next_appointment_id(con):
    nums = [int(r[0][1:]) for r in con.execute("SELECT appointment_id FROM appointments")
            if r[0][1:].isdigit()]
    return f"A{(max(nums) if nums else 0) + 1:02d}"


def recheck_appointment(con, patient_id, payload):
    """SR3: the conditions a proposal was validated against may have changed while it waited."""
    action = payload.get("action")
    if action in ("reschedule", "cancel"):
        appt = get_appointment(con, payload.get("appointment_id"))
        if appt is None or appt["patient_id"] != patient_id:
            return "appointment does not belong to this patient"
        if appt["status"] != "booked":
            return "appointment is no longer booked"
    if action in ("book", "reschedule"):
        slot = get_slot(con, payload.get("slot_id"))
        if slot is None:
            return "slot does not exist"
        if slot["status"] != "free":
            return "slot is no longer free"
    if action not in ("book", "reschedule", "cancel"):
        return f"unknown action {action!r}"
    return None


def _apply_appointment(con, patient_id, payload):
    action = payload["action"]
    if action == "cancel":
        appt = get_appointment(con, payload["appointment_id"])
        con.execute("UPDATE appointments SET status = 'cancelled' WHERE appointment_id = ?", (appt["appointment_id"],))
        con.execute("UPDATE slots SET status = 'free' WHERE slot_id = ?", (appt["slot_id"],))
        return {"status": "done", "appointment_id": appt["appointment_id"]}
    slot = get_slot(con, payload["slot_id"])
    con.execute("UPDATE slots SET status = 'busy' WHERE slot_id = ?", (slot["slot_id"],))
    if action == "reschedule":
        appt = get_appointment(con, payload["appointment_id"])
        con.execute("UPDATE slots SET status = 'free' WHERE slot_id = ?", (appt["slot_id"],))
        con.execute("UPDATE appointments SET slot_id = ?, practitioner_id = ?, start = ?, \"end\" = ? "
                    "WHERE appointment_id = ?",
                    (slot["slot_id"], slot["practitioner_id"], slot["start"], slot["end"], appt["appointment_id"]))
        return {"status": "done", "appointment_id": appt["appointment_id"]}
    new_id = _next_appointment_id(con)
    con.execute("INSERT INTO appointments VALUES (?, ?, ?, ?, ?, ?, ?, 'booked')",
                (new_id, patient_id, slot["practitioner_id"], slot["slot_id"],
                 payload.get("service") or "General consultation", slot["start"], slot["end"]))
    return {"status": "done", "appointment_id": new_id}


def decide_proposal(con, proposal, reviewer, approved, flags_shown):
    """Apply one decision in ONE transaction: effect + proposal status + audit row. Returns the result."""
    at = now_iso()
    pid, payload, patient_id = proposal["proposal_id"], proposal["payload"], proposal["patient_id"]
    with con:
        # sqlite3 opens a transaction only at the first write; take the lock now so the re-check is inside it.
        con.execute("BEGIN IMMEDIATE")
        current = con.execute("SELECT status FROM proposals WHERE proposal_id = ?", (pid,)).fetchone()[0]
        if current != "pending":
            return {"status": "skipped", "reason": f"already {current}"}
        if not approved:
            result, status = {"status": "rejected"}, "rejected"
        elif proposal["kind"] == "appointment":
            problem = recheck_appointment(con, patient_id, payload)
            if problem:
                result, status = {"status": "failed", "reason": problem}, "failed"
            else:
                result, status = _apply_appointment(con, patient_id, payload), "applied"
        elif proposal["kind"] == "reply":
            con.execute("INSERT INTO outbox (proposal_id, patient_id, text, approved_by, at) VALUES (?, ?, ?, ?, ?)",
                        (pid, patient_id, payload["text"], reviewer, at))
            result, status = {"status": "done"}, "applied"
        else:
            con.execute("INSERT INTO staff_queue (proposal_id, message_id, patient_id, queue, priority, reason, at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (pid, proposal["message_id"], patient_id, payload["queue"], payload["priority"],
                         payload.get("reason", ""), at))
            result, status = {"status": "done"}, "applied"
        con.execute("UPDATE proposals SET status = ? WHERE proposal_id = ?", (status, pid))
        con.execute("INSERT INTO audit_log (at, proposal_id, reviewer, decision, flags_shown, result) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (at, pid, reviewer, "approved" if approved else "rejected", json.dumps(flags_shown),
                     json.dumps(result)))
    return result
