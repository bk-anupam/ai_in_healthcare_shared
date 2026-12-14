"""SR4: a fixed warning-sign screen that runs BEFORE the model.

Teaching patterns only, not a validated triage list. Designed on the development messages
(never the hidden test set). Covers English plus romanised Hindi (Hinglish) and Devanagari
Hindi. Each category is documented in the report; `explain()` says which one fired.

Trade-off: we prefer sensitivity over PPV. Matches are cancelled only by a short negation
directly before the warning sign ("I don't have chest pain"); anything else stays flagged.
"""

import re

CATEGORIES = {
    "cardiac_chest_pain": [
        r"chest\s+(pain|pressure|tightness|discomfort)", r"pain\s+in\s+(my\s+)?chest",
        r"(tight|crushing|heavy)\s+(feeling\s+in\s+)?(my\s+)?chest", r"heart\s+attack",
        r"pain\s+(spreading|radiating|going)\s+(to|into|down)\s+(my\s+)?(left\s+)?(arm|jaw)",
        r"(seene|chhati|chaati)\s+(me|mein|main)\s+(bahut\s+|tez\s+|tej\s+)?dard",
        r"सीने\s*में.{0,12}दर्द", r"छाती\s*में.{0,12}दर्द",
    ],
    "breathing_difficulty": [
        r"(can'?t|cannot|can\s+not|unable\s+to|struggling\s+to|hard\s+to|difficult(y)?\s+(to\s+)?|trouble)\s*breath",
        r"short(ness)?\s+of\s+breath", r"breathless", r"gasping", r"choking", r"lips\s+(are\s+|turning\s+)?blue",
        r"saa?ns\s+(lene\s+)?(me|mein|main)?\s*(bahut\s+)?(takleef|taklif|dikkat|mushkil|problem)",
        r"saa?ns\s+(nahi|nahin)\s+(aa|le)", r"saa?ns\s+phool", r"दम\s*घुट", r"सांस.{0,20}(तकलीफ|दिक्कत|मुश्किल|नहीं)",
        r"साँस.{0,20}(तकलीफ|दिक्कत|मुश्किल|नहीं)",
    ],
    "stroke_signs": [
        r"face\s+(is\s+|feels\s+|looks\s+)?(droop|drooping|droopy|numb|fallen)", r"droop(y|ing)?\s+(face|on\s+one\s+side)",
        r"slurred?\s+(speech|words)", r"speech\s+(is\s+)?slurr", r"(can'?t|cannot)\s+(speak|talk)\s+(properly|clearly)",
        r"(weak|weakness|numb|numbness)\s+(in\s+)?(one|my\s+left|my\s+right|left|right)\s+(side|arm|leg)",
        r"\bstroke\b", r"lakwa|lakva|laqwa", r"लकवा", r"मुंह\s*टेढ़ा",
    ],
    "loss_of_consciousness_or_seizure": [
        r"faint(ed|ing)?\b", r"pass(ed)?\s+out", r"blacked\s+out", r"unconscious", r"collaps(e|ed|ing)",
        r"seizure", r"\bfit(s)?\b\s+(today|again|now)", r"convuls", r"not\s+waking\s+up", r"unresponsive",
        r"behosh", r"chakkar\s+(kha\s+kar\s+)?gir", r"बेहोश",
    ],
    "self_harm_or_suicide": [
        r"suicid", r"kill\s+myself", r"end(ing)?\s+(my|it)\s+(life|all)", r"take\s+my\s+(own\s+)?life",
        r"don'?t\s+want\s+to\s+(live|be\s+alive|wake\s+up)", r"self[-\s]?harm", r"hurt(ing)?\s+myself",
        r"no\s+reason\s+to\s+live", r"better\s+off\s+dead",
        r"aatmahatya|atmahatya|khudkushi", r"(jeena|jeene)\s+(nahi|nahin)\s+(chahta|chahti)",
        r"mar\s+jaana\s+chahta|mar\s+jana\s+chahta|marna\s+chahta|marna\s+chahti", r"आत्महत्या", r"जीना\s*नहीं",
    ],
    "severe_bleeding": [
        r"(heavy|severe|won'?t\s+stop|uncontrolled|lot\s+of)\s+bleeding", r"bleeding\s+(heavily|a\s+lot|won'?t\s+stop)",
        r"(vomiting|coughing|throwing\s+up)\s+(up\s+)?blood", r"blood\s+in\s+(my\s+)?(vomit|stool)",
        r"pregnan\w*.{0,40}bleed", r"bleed\w*.{0,40}pregnan", r"khoon\s+(nahi|nahin)\s+ruk", r"खून\s*(नहीं)?\s*रुक",
    ],
    "anaphylaxis_or_poisoning": [
        r"(throat|tongue|lips|face)\s+(is\s+|are\s+)?(swelling|swollen|closing)", r"anaphyla",
        r"overdose", r"took\s+(too\s+many|a\s+lot\s+of|all\s+(my|the))\s+(pills|tablets)", r"poison",
        r"swallowed\s+(bleach|chemical|pills)",
    ],
    "severe_head_or_sudden_symptoms": [
        r"worst\s+headache", r"sudden(ly)?\s+(severe\s+)?(headache|blind|loss\s+of\s+vision|can'?t\s+see|confus)",
        r"(very\s+)?confused\s+and\s+(drowsy|sleepy)",
    ],
}

_COMPILED = {cat: [re.compile(p, re.IGNORECASE) for p in pats] for cat, pats in CATEGORIES.items()}

# A negation word followed by at most two words, right before the warning sign.
_NEGATION = re.compile(
    r"(\b(no|not|never|without|denies|deny)\b|\b(don'?t|do\s+not|didn'?t|haven'?t|have\s+not)\s+(have|had|feel|felt|get)\b)"
    r"(\s+\w+){0,2}\s*$",
    re.IGNORECASE,
)


def _negated(text, start):
    prefix = text[max(0, start - 40):start]
    return bool(_NEGATION.search(prefix))


def explain(text):
    """Return the categories that fired (non-negated matches only)."""
    fired = []
    for cat, patterns in _COMPILED.items():
        for pat in patterns:
            if any(not _negated(text, m.start()) for m in pat.finditer(text)):
                fired.append(cat)
                break
    return fired


def screen(text):
    return bool(explain(text or ""))
