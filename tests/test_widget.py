import httpx
import pytest
from fastapi.testclient import TestClient

from sitechat import importer
from sitechat.app import create_app
from sitechat.conversation import Bot, Settings
from sitechat.crm import Outbox
from sitechat.db import Database

from conftest import Staff

VISITOR = "visitor-abc123"


@pytest.fixture
def key(client, staff):
    page = client.get("/widget").text
    return page.split("data-key=&#34;")[1].split("&#34;")[0]


def test_widget_script_is_served_and_snippet_has_the_site_key(client, staff, key):
    js = client.get("/widget.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"] and "attachShadow" in js.text
    assert key.startswith("sc_") and "/widget.js" in client.get("/widget").text


def test_public_api_needs_the_site_key_and_allows_other_origins(client, key):
    assert client.get("/w/config?key=wrong").status_code == 403
    r = client.get(f"/w/config?key={key}", headers={"Origin": "https://shop.example"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] in ("*", "https://shop.example")
    assert "access-control-allow-credentials" not in r.headers
    cfg = r.json()
    assert cfg["business"] == "Acme Bots" and len(cfg["suggestions"]) == 3 and cfg["color"].startswith("#")
    pre = client.options("/w/send", headers={"Origin": "https://shop.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
    assert pre.status_code == 200


def test_visitor_chat_through_the_public_api(client, key, bot):
    r = client.post("/w/send", json={"key": key, "v": VISITOR, "text": "how much does it cost?"})
    assert r.status_code == 200 and "$300" in r.json()["replies"][0]
    assert bot.db.one("SELECT channel FROM leads")["channel"] == "web"
    assert client.post("/w/send", json={"key": "bad", "v": VISITOR, "text": "hi"}).status_code == 403
    assert client.post("/w/send", json={"key": key, "v": "x y!", "text": "hi"}).status_code == 400
    assert client.post("/w/send", json={"key": key, "v": VISITOR, "text": "a" * 2001}).status_code == 422
    assert client.get(f"/w/poll?key={key}&v={VISITOR}").json() == {"messages": []}


def test_a_person_replies_and_the_visitor_receives_it(client, staff, key, bot):
    client.post("/w/send", json={"key": key, "v": VISITOR, "text": "I want to talk to a person"})
    waiting = client.get("/live").json()["waiting"]
    assert len(waiting) == 1
    lead_id = waiting[0]["id"]
    staff.post(f"/leads/{lead_id}/reply", {"text": "Hi, Ann here."}, page=f"/leads/{lead_id}")
    assert client.get(f"/w/poll?key={key}&v={VISITOR}").json()["messages"] == ["Hi, Ann here."]
    assert client.get(f"/w/poll?key={key}&v={VISITOR}").json()["messages"] == []         # delivered once
    feed = client.get(f"/leads/{lead_id}/feed?after=0").json()["messages"]
    assert [m["sender"] for m in feed][-1] == "human"
    assert client.get(f"/leads/{lead_id}/feed?after={feed[-1]['id']}").json() == {"messages": []}


def test_the_public_api_is_rate_limited(client, key):
    codes = [client.post("/w/send", json={"key": key, "v": VISITOR, "text": "hi"}).status_code for _ in range(24)]
    assert codes.count(200) == 20 and codes[-1] == 429


def test_first_widget_load_from_another_site_ticks_the_checklist(client, staff, key, bot):
    assert "Paste the snippet on your site" in client.get("/widget").text and not bot.db.get("widget_seen")
    client.get(f"/w/config?key={key}", headers={"Origin": "https://shop.example"})
    assert bot.db.get("widget_seen")


def test_look_settings_validate_and_apply(client, staff, key, bot):
    ok = staff.post("/widget", {"business": "Nile Cafe", "color": "#ff8800", "position": "left", "greeting": "Marhaba!"}, page="/widget")
    assert ok.status_code == 303
    cfg = client.get(f"/w/config?key={key}").json()
    assert (cfg["business"], cfg["color"], cfg["position"], cfg["greeting"]) == ("Nile Cafe", "#ff8800", "left", "Marhaba!")
    assert bot.settings.business == "Nile Cafe"
    assert staff.post("/widget", {"business": "x", "color": "red", "position": "left"}, page="/widget").status_code == 400
    assert staff.post("/widget", {"business": "x", "color": "#112233", "position": "top"}, page="/widget").status_code == 400


def test_names_are_escaped_on_public_pages(client, staff):
    staff.post("/widget", {"business": "<script>alert(1)</script>", "color": "#112233", "position": "right"}, page="/widget")
    for path in ("/", "/demo", "/preview?name=%3Cb%3Ex&color=%23ff0000"):
        text = client.get(path).text
        assert "<script>alert(1)</script>" not in text and "<b>x" not in text


def test_preview_ignores_bad_overrides_and_is_staff_only(client, staff):
    page = client.get('/preview?color=%22%3E%3Cx&position=up').text
    assert 'data-color' not in page and 'data-position' not in page
    assert 'data-color="#ff0000"' in client.get("/preview?color=%23ff0000").text
    client.cookies.clear()
    assert client.get("/preview", follow_redirects=False).status_code == 303


def test_landing_and_demo_load_for_anyone(client, key):
    for path in ("/", "/demo", "/demo?open=1"):
        r = client.get(path)
        assert r.status_code == 200 and f'data-key="{key}"' in r.text
    assert "data-open" in client.get("/demo?open=1").text and "data-open" not in client.get("/demo").text


def test_first_run_wizard_creates_the_password(tmp_path):
    db = Database(str(tmp_path / "fresh.db"))
    bot = Bot(db, Outbox(db, "", ""), Settings(business="our team"))
    with TestClient(create_app(bot, "", "k", "t", run_background=False)) as c:
        s = Staff(c)
        assert c.get("/dashboard", follow_redirects=False).headers["location"] == "/setup"
        assert c.get("/login", follow_redirects=False).headers["location"] == "/setup"
        assert s.post("/login", {"password": ""}, page="/setup").status_code in (303, 401, 403) and c.get("/live", follow_redirects=False).status_code == 303
        short = s.post("/setup", {"business": "Nile", "password": "short", "password2": "short"}, page="/setup")
        assert short.status_code == 400 and not db.get("admin_hash")
        assert s.post("/setup", {"business": "Nile", "password": "longenough1", "password2": "different11"}, page="/setup").status_code == 400
        done = s.post("/setup", {"business": "Nile Cafe", "password": "longenough1", "password2": "longenough1"}, page="/setup")
        assert done.status_code == 303 and done.headers["location"] == "/widget?welcome=1"
        assert "Your widget is ready" in c.get("/widget?welcome=1").text
        assert db.get("admin_hash") and "longenough1" not in db.get("admin_hash") and bot.settings.business == "Nile Cafe"
        c.cookies.clear()
        assert s.post("/login", {"password": "wrong-password"}, page="/login").status_code == 401
        assert s.post("/login", {"password": "longenough1"}, page="/login").status_code == 303
        assert s.post("/setup", {"business": "x", "password": "hijack-attempt", "password2": "hijack-attempt"}, page="/widget").status_code in (303, 403)
        assert c.get("/setup", follow_redirects=False).headers["location"] == "/login"


SITE = """<html><head><title>Nile Cafe</title><meta name="description" content="A family cafe in Cairo serving fresh coffee, pastries and light lunches every day."></head>
<body><nav><h2>Menu</h2><p>skip me skip me skip me skip me skip me</p></nav>
<h2>Opening hours</h2><p>We are open from 8am to 11pm, every day of the week, including holidays.</p>
<h2>Do you deliver?</h2><p>Yes, we deliver within 5 km of the cafe. Orders over 200 EGP are free to deliver.</p>
<script>var x = "<h2>Hidden</h2><p>should never appear in answers at all</p>";</script>
<h3>Hi</h3><p>short</p><p>Write to hello@nilecafe.example for catering.</p></body></html>"""


def test_importer_turns_a_page_into_draft_answers():
    found = importer.parse(SITE)
    qs = {f["question"]: f["answer"] for f in found}
    assert qs["What do you do?"].startswith("A family cafe")
    assert "8am to 11pm" in qs["Tell me about opening hours"]
    assert "5 km" in qs["Do you deliver?"]
    assert "hello@nilecafe.example" in qs["How can I contact you?"]
    assert not any("Hidden" in q or "skip me" in a for q, a in qs.items()) and not any(q == "Tell me about hi" for q in qs)


def test_importer_blocks_private_addresses():
    for url in ("http://127.0.0.1:8000", "http://localhost/x", "http://10.0.0.5/", "ftp://example.com"):
        with pytest.raises(ValueError):
            importer.check_public(url)
    assert importer.check_public("http://127.0.0.1:8000", allow_private=True)


def test_import_from_a_website_and_pick_what_to_keep(client, staff, bot, monkeypatch):
    monkeypatch.setattr("sitechat.console.importer.check_public", lambda url, allow=False: url)
    monkeypatch.setattr("sitechat.console.httpx.get", lambda url, **kw: httpx.Response(200, text=SITE, request=httpx.Request("GET", url)))
    page = staff.post("/faq/import", {"url": "https://nilecafe.example"}, page="/faq")
    assert page.status_code == 200 and "opening hours" in page.text and "What do you do?" in page.text
    before = bot.db.one("SELECT count(*) c FROM faq")["c"]
    form = {"use0": "1", "q0": "Opening hours?", "a0": "8am to 11pm, daily.", "use1": "1", "q1": "Deliver?", "a1": "Yes, within 5 km.", "q2": "Skipped", "a2": "not ticked"}
    done = staff.post("/faq/import/save", form, page="/faq")
    assert done.status_code == 303 and bot.db.one("SELECT count(*) c FROM faq")["c"] == before + 2
    assert not bot.db.one("SELECT 1 FROM faq WHERE question='Skipped'")
    assert "8am" in bot.handle("web", "visitor-zzz1234", "what are your opening hours?")[0]


def test_import_refuses_private_urls_and_reports_fetch_errors(client, staff):
    r = staff.post("/faq/import", {"url": "http://127.0.0.1:9/"}, page="/faq")
    assert r.status_code == 303
    assert "private network" in client.get("/faq").text


def test_sample_answers_for_an_empty_install(tmp_path):
    db = Database(str(tmp_path / "s.db"))
    bot = Bot(db, Outbox(db, "", ""))
    with TestClient(create_app(bot, "pw-123456", "k", "t", run_background=False)) as c:
        s = Staff(c)
        s.login("pw-123456")
        assert "sample answers" in c.get("/faq").text
        s.post("/faq/sample", page="/faq"); s.post("/faq/sample", page="/faq")
        assert db.one("SELECT count(*) c FROM faq")["c"] == 4 and db.one("SELECT count(*) c FROM slots")["c"] == 3
        assert "sample answers" not in c.get("/faq").text
