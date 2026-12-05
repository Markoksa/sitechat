import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

from sitechat.crm import Outbox, sign
from sitechat.channels import TelegramChannel


def say(bot, text, user="u1", channel="web", name=None):
    return bot.handle(channel, user, text, name)


def lead(bot, user="u1", channel="web"):
    return bot.db.one("SELECT * FROM leads WHERE channel=? AND user_ref=?", (channel, user))


def events(db):
    return [json.loads(r["payload"]) | {"event": r["event"]} for r in db.all("SELECT * FROM outbox ORDER BY id")]


def test_greeting_and_faq_answer(bot):
    assert "Acme Bots" in say(bot, "hello", name="Sara")[0] and "Sara" in say(bot, "hey")[0]
    assert say(bot, "what is the price?")[0].startswith("Projects start at $300")
    assert "email or phone" in say(bot, "what does it cost?", user="u2")[1]
    assert lead(bot)["status"] == "engaged"


def test_unknown_question_asks_for_contact_then_hands_over(bot):
    r = say(bot, "do you integrate with my fridge?")
    assert "email or phone" in r[0] and lead(bot)["state"] == "chat"
    r = say(bot, "my email is sam@shop.io")
    assert lead(bot)["email"] == "sam@shop.io" and lead(bot)["status"] == "qualified"
    r = say(bot, "do you integrate with my fridge?")
    assert "passing you to a teammate" in r[0] and lead(bot)["state"] == "handover"
    assert say(bot, "hello??") == []                                      # the bot stays quiet once a person owns it


def test_qualification_events_fire_once_and_score_rises(bot):
    say(bot, "hi")
    say(bot, "how much for a shop bot?")
    say(bot, "I'm Lina, lina@x.com and +201001112223, I want to buy")
    say(bot, "another question about delivery time")
    names = [e["event"] for e in events(bot.db)]
    assert names.count("lead.created") == 1 and names.count("lead.qualified") == 1
    l = lead(bot)
    assert l["name"] == "Lina" and l["phone"] == "+201001112223" and l["score"] >= 60


def test_booking_flow_and_double_booking_protection(bot):
    r = say(bot, "can I book a call?")
    assert "1. Tue 14:00" in r[0] and lead(bot)["state"] == "choosing_slot"
    assert "number from 1 to 3" in say(bot, "whenever")[0]
    r = say(bot, "2")
    assert "Booked: Wed 10:00" in r[0] and lead(bot)["status"] == "booked" and lead(bot)["state"] == "chat"
    r2 = say(bot, "book a demo please", user="u2")
    assert "Wed 10:00" not in r2[0] and "1. Tue 14:00" in r2[0] and "2. Thu 16:30" in r2[0]
    bot.db.run("UPDATE slots SET taken_by=? WHERE label='Tue 14:00'", (lead(bot)["id"],))          # someone grabs it first
    r3 = say(bot, "1", user="u2")
    assert "just taken" in r3[0] or "Booked: Thu" in r3[0]
    assert [e["event"] for e in events(bot.db)].count("booking.created") >= 1


def test_no_free_slots_goes_to_a_person(bot):
    bot.db.run("UPDATE slots SET taken_by=999")
    assert "passing you" in say(bot, "book a call")[0] and lead(bot)["state"] == "handover"


def test_asking_for_a_human_and_opt_out(bot):
    assert "teammate" in say(bot, "I want to talk to a real person")[0]
    assert events(bot.db)[-1]["event"] == "handover.requested"
    say(bot, "stop", user="u2")
    assert lead(bot, "u2")["state"] == "optout" and lead(bot, "u2")["score"] == 0
    assert say(bot, "price?", user="u2") == []                              # silence after opt-out
    assert "Welcome back" in say(bot, "START", user="u2")[0] and lead(bot, "u2")["state"] == "chat"


def test_followups_are_timed_limited_and_respect_state(bot):
    say(bot, "what is the price?")
    l = lead(bot)
    assert bot.due_followups(now=l["last_user"] + 3 * 3600) == []
    due = bot.due_followups(now=l["last_user"] + 5 * 3600)
    assert [d["id"] for d in due] == [l["id"]] and "just checking in" in bot.nudge_text(due[0])
    bot.mark_nudged(due[0], "x", True)
    assert bot.due_followups(now=l["last_user"] + 10 * 3600) == []          # second nudge waits for 24 h
    due = bot.due_followups(now=l["last_user"] + 25 * 3600)
    assert "last note" in bot.nudge_text(due[0])
    bot.mark_nudged(due[0], "y", True)
    assert bot.due_followups(now=l["last_user"] + 999 * 3600) == []          # never more than the schedule
    say(bot, "ok thanks")
    assert lead(bot)["nudges"] == 0                                         # an answer resets the schedule
    say(bot, "book a call", user="u3"); say(bot, "human please", user="u4")
    far = time.time() + 999 * 3600
    assert {d["user_ref"] for d in bot.due_followups(now=far)} == {"u1"}     # booking-in-progress and handover leads are left alone


def test_human_reply_delivery_and_polling(bot):
    say(bot, "hello", user="u9", channel="telegram")
    l = lead(bot, "u9", "telegram")
    sent = []
    assert bot.human_reply(l["id"], "Hi, Ann here", send=lambda lead, text: sent.append(text)) and sent == ["Hi, Ann here"]
    def boom(lead, text): raise RuntimeError("blocked")
    assert not bot.human_reply(l["id"], "second", send=boom)
    say(bot, "hi", user="w1")
    wl = lead(bot, "w1")
    bot.human_reply(wl["id"], "from a person")
    assert bot.undelivered("web", "w1") == ["from a person"] and bot.undelivered("web", "w1") == [] and bot.undelivered("web", "ghost") == []


# ----- CRM outbox against a real local receiver -----
class Receiver(BaseHTTPRequestHandler):
    got, fail = [], True

    def log_message(self, *a): pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if Receiver.fail:
            self.send_response(500); self.end_headers(); return
        Receiver.got.append((self.headers["X-Leadbot-Signature"], body))
        self.send_response(200); self.end_headers()


def test_crm_events_are_signed_retried_and_never_lost(db):
    Receiver.got, Receiver.fail = [], True
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    box = Outbox(db, f"http://127.0.0.1:{srv.server_port}/hook", "topsecret")
    box.push("lead.created", {"id": 1, "name": "Sara"})
    async def go(now):
        async with httpx.AsyncClient() as c:
            return await box.flush(c, now=now)
    t = time.time()
    assert asyncio.run(go(t)) == 0 and box.pending() == 1                          # the CRM is down: kept
    row = db.one("SELECT * FROM outbox")
    assert row["attempts"] == 1 and "HTTPStatusError" in row["last_error"] and row["next_try"] > t + 20
    assert asyncio.run(go(t + 5)) == 0                                             # backed off, not retried yet
    Receiver.fail = False
    assert asyncio.run(go(t + 120)) == 1 and box.pending() == 0
    sig, body = Receiver.got[0]
    assert sig == sign("topsecret", body) and json.loads(body)["event"] == "lead.created"
    srv.shutdown()


def test_outbox_is_off_without_a_url(db):
    box = Outbox(db)
    box.push("x", {})
    assert box.pending() == 0


# ----- Telegram over a mocked Bot API -----
def test_telegram_channel_conversation_and_group_ignored(bot):
    calls = []
    def handler(req):
        calls.append(json.loads(req.content)); return httpx.Response(200, json={"ok": True, "result": True})
    ch = TelegramChannel("1:x", bot, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    upd = lambda text, kind="private": {"update_id": 1, "message": {"chat": {"id": 7, "type": kind}, "from": {"first_name": "Omar"}, "text": text}}
    asyncio.run(ch.handle_update(upd("/start")))
    asyncio.run(ch.handle_update(upd("what is the price")))
    asyncio.run(ch.handle_update(upd("price in group", "group")))
    asyncio.run(ch.handle_update({"update_id": 2, "message": {"chat": {"id": 7, "type": "private"}, "photo": []}}))
    assert "Omar" in calls[0]["text"] and "$300" in calls[1]["text"] and len(calls) == 3        # greeting, answer, quote hint
    assert lead(bot, "7", "telegram")["name"] == "Omar"
