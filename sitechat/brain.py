"""Understanding a message without an AI service: intent rules, contact detail extraction and FAQ retrieval.
An optional LLM can rephrase the answer, but it is only ever given the matching FAQ entries, so it cannot invent prices or promises."""
from __future__ import annotations

import math
import re
from collections import Counter

STOP = set("a an the is are was were to of and or for in on at it my me i you your we our do does can how what when where which with be this that there any have has about please hi hello hey".split())
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,16}\d(?!\w)")
NAME = re.compile(r"\b(?:my name is|i am|i'm|this is|call me)\s+([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)", re.I)

INTENTS = {
    "human": ["human", "agent", "real person", "talk to someone", "speak to someone", "representative", "manager", "call me", "a person", "a human", "somebody"],
    "booking": ["book", "appointment", "schedule", "meeting", "demo", "call", "slot", "available", "reserve"],
    "pricing": ["price", "pricing", "cost", "how much", "quote", "fee", "rates", "budget", "subscription", "plan"],
    "buy": ["buy", "purchase", "order", "sign up", "get started", "start now", "interested", "hire", "need a"],
    "stop": ["stop", "unsubscribe", "not interested", "leave me alone", "no thanks", "don't contact"],
    "thanks": ["thanks", "thank you", "great", "perfect", "awesome"],
    "greeting": ["hi", "hello", "hey", "good morning", "good evening"],
}


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9']+", text.lower()):
        if w in STOP:
            continue
        if w.endswith("ies") and len(w) > 4:
            w = w[:-3] + "y"
        elif w.endswith("ing") and len(w) > 5:
            w = w[:-3]
        elif w.endswith("s") and not w.endswith("ss") and len(w) > 3:
            w = w[:-1]
        out.append(w)
    return out


_PATTERNS = {k: re.compile(r"\b(?:" + "|".join(re.escape(w) for w in v) + r")", re.I) for k, v in INTENTS.items()}


def intent_of(text: str) -> str:
    for intent, pattern in _PATTERNS.items():
        if pattern.search(text):
            if intent == "greeting" and len(text.split()) > 4:
                continue
            return intent
    return "question" if "?" in text else "other"


def contact_details(text: str) -> dict:
    found = {}
    m = EMAIL.search(text)
    if m:
        found["email"] = m.group(0).lower()
    p = PHONE.search(EMAIL.sub("", text))
    if p:
        found["phone"] = re.sub(r"[^\d+]", "", p.group(0))
    n = NAME.search(text)
    if n:
        found["name"] = n.group(1).title()
    return found


class FaqIndex:
    """Small TF-IDF over question, keywords and answer. Good enough for a few hundred entries and fully explainable."""

    def __init__(self, rows):
        self.rows = list(rows)
        self.docs = [Counter(tokens(r["question"]) * 3 + tokens(r["keywords"]) * 3 + tokens(r["answer"])) for r in self.rows]
        n = max(len(self.docs), 1)
        df = Counter(t for d in self.docs for t in d)
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}

    def search(self, text: str, limit: int = 3):
        plain = " ".join(re.findall(r"\w+", text.lower()))
        for row in self.rows:
            if plain and plain == " ".join(re.findall(r"\w+", row["question"].lower())):
                return [(1.0, row)]
        q = Counter(tokens(text))
        if not q:
            return []
        scored = []
        for row, doc in zip(self.rows, self.docs):
            norm = math.sqrt(sum((v * self.idf[t]) ** 2 for t, v in doc.items())) or 1
            score = sum(q[t] * doc[t] * self.idf.get(t, 0) ** 2 for t in q if t in doc) / (norm * math.sqrt(sum(q.values())))
            if score > 0:
                scored.append((score, row))
        scored.sort(key=lambda x: -x[0])
        return scored[:limit]


MIN_CONFIDENCE = 0.25


def score_lead(previous: int, intent: str, new_contacts: int) -> int:
    """0-100. Buying signals and newly shared contact details add points. Only an opt-out resets it."""
    if intent == "stop":
        return 0
    gain = {"buy": 25, "booking": 20, "pricing": 15, "human": 10, "question": 3}.get(intent, 0) + 18 * new_contacts
    return min(100, previous + gain)


def tier(score: int) -> str:
    return "hot" if score >= 60 else "warm" if score >= 30 else "cold"
