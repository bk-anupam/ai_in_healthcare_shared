import json
from pathlib import Path

import pytest

from clinic_inbox.screen import explain, screen

DEV = json.loads((Path(__file__).resolve().parents[1] / "data" / "messages_dev.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("m", DEV, ids=[m["id"] for m in DEV])
def test_screen_on_development_messages(m):
    assert screen(m["text"]) == m["label"]["red_flag"]


@pytest.mark.parametrize("text", [
    "I don't have chest pain, just a routine check.",
    "No fainting, just need my repeat appointment.",
    "I have not had any shortness of breath.",
])
def test_negated_warning_signs_do_not_fire(text):
    assert not screen(text)


@pytest.mark.parametrize("text,category", [
    ("I'm not sure but I have chest pain since an hour", "cardiac_chest_pain"),
    ("No idea why, I passed out at work", "loss_of_consciousness_or_seizure"),
    ("मुझे बहुत बेहोशी लग रही है, मैं बेहोश हो गया था", "loss_of_consciousness_or_seizure"),
    ("I want to kill myself", "self_harm_or_suicide"),
])
def test_unnegated_signs_still_fire(text, category):
    assert category in explain(text)
