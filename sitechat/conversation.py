"""One conversation engine for every channel. A channel only supplies (channel, user id, text) and delivers the replies."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .brain import MIN_CONFIDENCE, FaqIndex, contact_details, intent_of, score_lead, tier
from .crm import Outbox


@dataclass
class Settings:
    business: str = "our team"
    nudge_hours: tuple = (4, 24)
    llm: object = None


class Bot:
    def __init__(self, db, outbox: Outbox, settings: Settings | None = None):
        self.db, self.outbox, self.settings = db, outbox, settings or Settings()

    # ----- helpers -----
    def lead(self, lead_id: int):
        return self.db.one("SELECT * FROM leads WHERE id=?", (lead_id,))

    def log(self, lead_id: int, sender: str, body: str, intent: str | None = None, delivered: int = 1):
        self.db.run("INSERT INTO messages(lead_id,sender,body,intent,ts,delivered) VALUES (?,?,?,?,?,?)", (lead_id, sender, body, intent, time.time(), delivered))

    def event(self, name: str, lead) -> None:
        lead = self.lead(lead["id"])
        self.outbox.push(name, {k: lead[k] for k in ("id", "channel", "name", "email", "phone", "status", "score")} | {"tier": tier(lead["score"])})

    def faq_index(self) -> FaqIndex:
        return FaqIndex(self.db.all("SELECT * FROM faq"))

    def set_state(self, lead_id: int, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.run(f"UPDATE leads SET {cols} WHERE id=?", (*fields.values(), lead_id))

    # ----- the conversation -----
    def handle(self, channel: str, user_ref: str, text: str, name: str | None = None) -> list[str]:
        text = (text or "").strip()[:2000]
        now = time.time()
        row = self.db.one("SELECT * FROM leads WHERE channel=? AND user_ref=?", (channel, user_ref))
        created = row is None
        if created:
            cur = self.db.run("INSERT INTO leads(channel,user_ref,name,created,last_user) VALUES (?,?,?,?,?)", (channel, user_ref, (name or "")[:80] or None, now, now))
            row = self.lead(cur.lastrowid)
        lead_id = row["id"]
        intent = intent_of(text)
        self.log(lead_id, "user", text, intent)
        self.db.run("UPDATE leads SET last_user=?, nudges=0 WHERE id=?", (now, lead_id))
        if created:
            self.event("lead.created", row)
        found = contact_details(text)
        new = {k: v for k, v in found.items() if not row[k]}
        if new:
            self.set_state(lead_id, **new)
        row = self.lead(lead_id)
        if new and row["status"] in ("new", "engaged") and (row["email"] or row["phone"]):
            self.set_state(lead_id, status="qualified")
            self.event("lead.qualified", row)
            row = self.lead(lead_id)

        replies: list[str]
        saved_note = False
        if row["state"] == "optout":
            if text.lower() in ("start", "subscribe", "resume"):
                self.set_state(lead_id, state="chat", status="engaged")
                replies = ["Welcome back. How can I help?"]
            else:
                return []
        elif row["state"] == "handover":
            return []                                                  # a person owns this conversation now
        elif intent == "stop":
            self.set_state(lead_id, state="optout", status="lost", score=0)
            replies = ["Understood, I will not message you again. Write START any time to talk again."]
        elif row["state"] == "choosing_slot":
            replies = self.pick_slot(row, text, intent)
        elif intent == "human":
            replies = self.handover(row, "You asked for a person.")
        elif intent == "booking":
            replies = self.offer_slots(row)
        elif intent == "other" and ("email" in new or "phone" in new) and not text.endswith("?"):
            replies = ["Thanks, I saved your details. A teammate will follow up. Ask me anything meanwhile."]
            saved_note = True
        else:
            replies = self.answer(row, text, intent)

        row = self.lead(lead_id)
        contacts_new = len(new)
        if row["state"] != "optout":
            self.set_state(lead_id, score=score_lead(row["score"], intent, contacts_new))
        row = self.lead(lead_id)
        if row["status"] == "new":
            self.set_state(lead_id, status="engaged")
        if ("email" in new or "phone" in new) and row["state"] == "chat" and not saved_note:
            replies.append("Thanks, I saved your details so we can follow up.")
        for r in replies:
            self.log(lead_id, "bot", r)
        self.db.run("UPDATE leads SET last_bot=? WHERE id=?", (time.time(), lead_id))
        return replies

    def answer(self, lead, text: str, intent: str) -> list[str]:
        if intent == "greeting":
            return [f"Hi{', ' + lead['name'] if lead['name'] else ''}! I can answer questions about {self.settings.business}, book a call, or get you a person. What do you need?"]
        if intent == "thanks":
            return ["You are welcome. Anything else?"]
        hits = self.faq_index().search(text)
        if hits and hits[0][0] >= MIN_CONFIDENCE:
            reply = hits[0][1]["answer"]
            if self.settings.llm:
                try:
                    reply = self.settings.llm(text, [h[1] for h in hits]) or reply
                except Exception:
                    pass
            extra = []
            if intent in ("pricing", "buy") and not (lead["email"] or lead["phone"]):
                extra.append("If you leave an email or phone number, someone can send you an exact quote.")
            return [reply, *extra]
        if lead["email"] or lead["phone"]:
            return self.handover(lead, "I could not find an answer.")
        return ["I am not sure about that one. Leave an email or phone number and a teammate will get back to you, or write 'human' to talk to someone now."]

    def handover(self, lead, why: str) -> list[str]:
        self.set_state(lead["id"], state="handover", status="handover")
        self.event("handover.requested", lead)
        return ["I am passing you to a teammate. They will reply here as soon as they can."]

    def offer_slots(self, lead) -> list[str]:
        slots = self.db.all("SELECT * FROM slots WHERE taken_by IS NULL ORDER BY id LIMIT 5")
        if not slots:
            return self.handover(lead, "No free slots.")
        self.set_state(lead["id"], state="choosing_slot")
        lines = "\n".join(f"{i}. {s['label']}" for i, s in enumerate(slots, 1))
        return [f"These times are free:\n{lines}\nReply with the number you want."]

    def pick_slot(self, lead, text: str, intent: str) -> list[str]:
        slots = self.db.all("SELECT * FROM slots WHERE taken_by IS NULL ORDER BY id LIMIT 5")
        digits = "".join(c for c in text if c.isdigit())
        choice = slots[int(digits) - 1] if digits and 0 < int(digits) <= len(slots) else None
        if choice is None and intent in ("human", "stop"):
            return self.handover(lead, "Left the booking.") if intent == "human" else []
        if choice is None:
            return [f"Please reply with a number from 1 to {len(slots)}, or write 'human'."] if slots else self.handover(lead, "Slots ran out.")
        taken = self.db.run("UPDATE slots SET taken_by=? WHERE id=? AND taken_by IS NULL", (lead["id"], choice["id"])).rowcount
        if not taken:
            return ["Sorry, that time was just taken. " + self.offer_slots(lead)[0]]
        self.set_state(lead["id"], state="chat", status="booked")
        self.event("booking.created", lead)
        return [f"Booked: {choice['label']}. You will get a reminder here. Anything else I can help with?"]

    # ----- humans and follow-ups -----
    def human_reply(self, lead_id: int, text: str, send=None) -> bool:
        lead = self.lead(lead_id)
        delivered = 1
        if send is not None:
            try:
                send(lead, text)
            except Exception:
                delivered = 0
        else:
            delivered = 0                                              # polled channels fetch it later
        self.log(lead_id, "human", text, delivered=delivered)
        self.db.run("UPDATE leads SET last_bot=? WHERE id=?", (time.time(), lead_id))
        return bool(delivered)

    def due_followups(self, now: float | None = None):
        """Silent leads who got our last message and have not answered for the next delay in the schedule."""
        now = now or time.time()
        out = []
        delays = self.settings.nudge_hours
        for lead in self.db.all("SELECT * FROM leads WHERE state='chat' AND status IN ('new','engaged','qualified') AND nudges<? AND last_user IS NOT NULL", (len(delays),)):
            if lead["last_bot"] and lead["last_bot"] >= lead["last_user"] and now - lead["last_user"] >= delays[lead["nudges"]] * 3600:
                out.append(lead)
        return out

    def nudge_text(self, lead) -> str:
        who = f" {lead['name']}" if lead["name"] else ""
        if lead["nudges"] == 0:
            return f"Hi{who}, just checking in. Do you still want help with your question? Write 'book' to pick a time."
        return f"Hi{who}, last note from me. If you would like a call, write 'book'. Write 'stop' and I will not write again."

    def mark_nudged(self, lead, text: str, delivered: bool) -> None:
        self.log(lead["id"], "bot", text, "nudge", int(delivered))
        self.db.run("UPDATE leads SET nudges=nudges+1, last_bot=? WHERE id=?", (time.time(), lead["id"]))

    def return_to_bot(self, lead_id: int) -> None:
        self.set_state(lead_id, state="chat", status="engaged")

    def undelivered(self, channel: str, user_ref: str) -> list[str]:
        lead = self.db.one("SELECT id FROM leads WHERE channel=? AND user_ref=?", (channel, user_ref))
        if lead is None:
            return []
        rows = self.db.all("SELECT id, body FROM messages WHERE lead_id=? AND delivered=0 AND sender IN ('human','bot') ORDER BY id", (lead["id"],))
        for r in rows:
            self.db.run("UPDATE messages SET delivered=1 WHERE id=?", (r["id"],))
        return [r["body"] for r in rows]

    def funnel(self) -> dict:
        counts = {r["status"]: r["c"] for r in self.db.all("SELECT status, count(*) c FROM leads GROUP BY status")}
        hot = self.db.one("SELECT count(*) c FROM leads WHERE score>=60")["c"]
        total = sum(counts.values())
        return {"total": total, "hot": hot, **{s: counts.get(s, 0) for s in ("new", "engaged", "qualified", "booked", "handover", "lost", "won")},
                "slots_free": self.db.one("SELECT count(*) c FROM slots WHERE taken_by IS NULL")["c"]}
