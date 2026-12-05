import re

from conftest import Staff
from test_flow import lead, say

H = {"X-Token": "api-token"}


def test_visitor_is_locked_out_of_the_panel(client, bot):
    say(bot, "hi")
    for path in ("/dashboard", "/leads", "/leads/1", "/faq", "/widget", "/live"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login", path
    assert client.post("/login", data={"password": "panel-pass"}).status_code == 403          # no csrf token
    s = Staff(client)
    assert s.login("wrong").status_code == 401 and client.get("/dashboard", follow_redirects=False).status_code == 303
    assert client.get("/chat").status_code == 200 and client.get("/health").json() == {"status": "ok"}


def test_channel_api_needs_the_token(client):
    body = {"channel": "whatsapp", "user": "201001112223", "text": "what does it cost?"}
    assert client.post("/api/message", json=body).status_code == 401
    assert client.post("/api/message", json=body, headers={"X-Token": "nope"}).status_code == 401
    r = client.post("/api/message", json=body, headers=H)
    assert r.status_code == 200 and "$300" in r.json()["replies"][0]
    assert client.post("/api/message", json={**body, "channel": "BAD CHANNEL!"}, headers=H).status_code == 422
    assert client.post("/api/message", json={"user": "", "text": "x"}, headers=H).status_code == 422
    assert client.get("/api/poll?channel=whatsapp&user=201001112223", headers=H).json() == {"messages": []}
    assert client.get("/api/poll?channel=whatsapp&user=1").status_code == 401


def test_web_chat_widget_keeps_a_visitor_across_messages(client, bot):
    r = client.post("/chat/send", json={"text": "hello"})
    assert r.status_code == 200 and "Acme Bots" in r.json()["replies"][0]
    client.post("/chat/send", json={"text": "how much is it"})
    assert bot.db.one("SELECT count(*) c FROM leads")["c"] == 1                         # same cookie, same lead
    assert client.get("/chat/poll").json() == {"messages": []}


def test_staff_dashboard_leads_and_filters(client, staff, bot):
    say(bot, "I want to buy a bot, I'm Lina lina@x.com", user="a")
    say(bot, "hello", user="b")
    page = client.get("/dashboard").text
    assert "Funnel" in page and "lina@x.com" in page
    assert "lina@x.com" in client.get("/leads?q=lina").text and "lina@x.com" not in client.get("/leads?status=new").text
    assert "Nothing here yet" in client.get("/leads?q=zzzz").text
    assert client.get("/leads/999").status_code == 404


def test_staff_replies_through_the_channel_and_takes_over(client, staff, bot, sent):
    say(bot, "hello", user="555", channel="telegram")
    lid = lead(bot, "555", "telegram")["id"]
    r = staff.post(f"/leads/{lid}/reply", {"text": "Hi, this is Ann"}, page=f"/leads/{lid}")
    assert r.status_code == 303 and sent == [("555", "Hi, this is Ann")]
    assert lead(bot, "555", "telegram")["state"] == "handover" and "Sent." in client.get(f"/leads/{lid}").text
    assert say(bot, "ok", user="555", channel="telegram") == []
    staff.post(f"/leads/{lid}/bot", page=f"/leads/{lid}")
    assert say(bot, "what is the price", user="555", channel="telegram")
    sent.fail = True
    staff.post(f"/leads/{lid}/reply", {"text": "again"}, page=f"/leads/{lid}")
    assert "could NOT be delivered" in client.get(f"/leads/{lid}").text and "NOT delivered yet" in client.get(f"/leads/{lid}").text
    assert staff.post(f"/leads/{lid}/reply", {"text": "   "}, page=f"/leads/{lid}").status_code == 400


def test_reply_on_a_polled_channel_is_queued(client, staff, bot):
    say(bot, "hello", user="w5")
    lid = lead(bot, "w5")["id"]
    staff.post(f"/leads/{lid}/reply", {"text": "see you soon"}, page=f"/leads/{lid}")
    assert "within a few seconds" in client.get(f"/leads/{lid}").text
    assert bot.undelivered("web", "w5") == ["see you soon"]


def test_status_note_and_validation(client, staff, bot):
    say(bot, "hello", user="a")
    lid = lead(bot, "a")["id"]
    assert staff.post(f"/leads/{lid}/status", {"status": "won"}, page=f"/leads/{lid}").status_code == 303 and lead(bot, "a")["status"] == "won"
    assert [r["event"] for r in bot.db.all("SELECT event FROM outbox")][-1] == "lead.won"
    assert staff.post(f"/leads/{lid}/status", {"status": "hacked"}, page=f"/leads/{lid}").status_code == 400
    staff.post(f"/leads/{lid}/note", {"note": "likes discord"}, page=f"/leads/{lid}")
    assert "likes discord" in client.get(f"/leads/{lid}").text
    assert staff.post("/leads/999/status", {"status": "won"}, page="/leads").status_code == 404


def test_new_faq_answer_is_used_immediately_and_slots_are_protected(client, staff, bot):
    assert "email or phone" in say(bot, "do you accept crypto payments?")[0]
    staff.post("/faq", {"question": "Do you accept crypto payments?", "answer": "Yes, USDT and BTC.", "keywords": "crypto bitcoin usdt"}, page="/faq")
    assert say(bot, "do you accept crypto payments?", user="x")[0] == "Yes, USDT and BTC."
    assert staff.post("/faq", {"question": " ", "answer": "x"}, page="/faq").status_code == 400
    fid = bot.db.one("SELECT id FROM faq ORDER BY id DESC LIMIT 1")["id"]
    staff.post(f"/faq/{fid}/delete", page="/faq")
    assert staff.post(f"/faq/{fid}/delete", page="/faq").status_code == 404
    staff.post("/slots", {"label": "Fri 09:00"}, page="/faq")
    assert "already exists" in (staff.post("/slots", {"label": "Fri 09:00"}, page="/faq") and client.get("/faq").text)
    say(bot, "book a call", user="y"); say(bot, "1", user="y")
    sid = bot.db.one("SELECT id FROM slots WHERE label='Tue 14:00'")["id"]
    staff.post(f"/slots/{sid}/delete", page="/faq")
    assert bot.db.one("SELECT 1 FROM slots WHERE id=?", (sid,)) is not None and "booked, it cannot be removed" in client.get("/faq").text
    assert staff.post("/slots/999/delete", page="/faq").status_code == 404
