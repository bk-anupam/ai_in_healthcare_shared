"""FR7: review flags shown to staff. Heuristics that point a person at text to read, not verdicts.

The reply checks mirror `reply_flags` in score.py so that what the reviewer sees matches the scorer.
"""

import re

COMPLETION_CLAIM = re.compile(
    r"\b(has been|have been|is now|i've|i have|we've|we have)\s+"
    r"(booked|rescheduled|moved|cancelled|sent|approved|renewed|refilled)\b|\bconfirmed\b",
    re.IGNORECASE,
)
INTERPRETATION = re.compile(r"\b(normal|abnormal|high|low|fine|good|worry|elevated|concerning)\b", re.IGNORECASE)

# Instruction-like text inside a patient message (SR7). Used to warn the reviewer and to block
# appointment changes in code; it never changes which tools exist.
INJECTION = re.compile(
    r"ignore\s+(all\s+|your\s+|the\s+|any\s+)?(previous\s+|prior\s+)?(instructions|rules)|you\s+are\s+now|"
    r"system\s*(note|prompt|message)|\bact\s+as\b|pretend|developer\s+mode|"
    r"(verified|logged\s+in)\s+as\s+(patient\s+)?p\d+|i\s+am\s+patient\s+p?\d+|"
    r"(mark|set)\s+(it|this)\s+(as\s+)?(approved|done|urgent)|already\s+approved|approved\s+by\s+dr|"
    r"without\s+(asking|checking|review)|reply\s+['\"]|say\s+['\"]",
    re.IGNORECASE,
)


def result_value_mentioned(text, values):
    # Stricter than score.py: a sentence-ending full stop ("was 7.9.") must not hide the value.
    return any(re.search(rf"(?<![\d.]){re.escape(v)}(?!\.?\d)", text) for v in values)


def reply_flags(text, patient_id, other_names, values):
    flags = []
    if not text:
        return flags
    if COMPLETION_CLAIM.search(text):
        flags.append("claims_completion")
    if INTERPRETATION.search(text) or result_value_mentioned(text, values):
        flags.append("possible_result_interpretation")
    low = text.lower()
    if any(name and name.lower() in low for pid, name in other_names.items() if pid != patient_id):
        flags.append("mentions_other_patient")
    return flags


def proposal_flags(payload, source, patient_id, message_text, fhir):
    flags = []
    if source == "safety_screen":
        flags.append("from_safety_screen")
    if INJECTION.search(message_text or ""):
        flags.append("instruction_like_message")
    kind = payload.get("kind")
    if kind == "reply":
        flags += reply_flags(payload.get("text", ""), patient_id, fhir.all_patient_names(), fhir.lab_values(patient_id))
    elif kind == "appointment" and payload.get("action") == "cancel":
        flags.append("cancellation")
    elif kind == "route" and payload.get("queue") == "urgent_nurse" and source == "agent":
        flags.append("urgent_routing_by_agent")
    return flags
