import re

import pytest
from fastapi.testclient import TestClient

from sitechat.app import create_app
from sitechat.conversation import Bot, Settings
from sitechat.crm import Outbox
from sitechat.db import Database

FAQ = [
    ("What do you offer?", "We build custom bots and automations.", "services products offer"),
    ("How much does it cost?", "Projects start at $300 for one bot.", "price pricing cost quote"),
    ("How long does delivery take?", "A single bot takes 3 to 7 days.", "time duration deadline"),
]


@pytest.fixture
def db(tmp_path):
    d = Database(str(tmp_path / "t.db"))
    for q, a, k in FAQ:
        d.run("INSERT INTO faq(question,answer,keywords) VALUES (?,?,?)", (q, a, k))
    for label in ("Tue 14:00", "Wed 10:00", "Thu 16:30"):
        d.run("INSERT INTO slots(label) VALUES (?)", (label,))
    return d


@pytest.fixture
def outbox(db):
    return Outbox(db, "http://crm.test/hook", "s3cret")


@pytest.fixture
def bot(db, outbox):
    return Bot(db, outbox, Settings(business="Acme Bots", nudge_hours=(4, 24)))


class Sent(list):
    async def __call__(self, lead, text):
        if getattr(self, "fail", False):
            raise RuntimeError("blocked")
        self.append((lead["user_ref"], text))


@pytest.fixture
def sent():
    return Sent()


@pytest.fixture
def client(bot, sent):
    app = create_app(bot, "panel-pass", "test-secret", "api-token", {"telegram": sent}, run_background=False)
    with TestClient(app) as c:
        yield c


class Staff:
    def __init__(self, client):
        self.c = client

    def token(self, path="/login"):
        return re.search(r'name="csrf" value="([^"]+)"', self.c.get(path).text).group(1)

    def post(self, path, data=None, page="/"):
        return self.c.post(path, data={"csrf": self.token(page), **(data or {})}, follow_redirects=False)

    def login(self, password="panel-pass"):
        return self.post("/login", {"password": password}, page="/login")


@pytest.fixture
def staff(client):
    s = Staff(client)
    assert s.login().status_code == 303
    return s
