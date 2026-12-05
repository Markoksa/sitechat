"""Pushes events to your CRM (or Zapier, Make, n8n) with a signed webhook. Events go to an outbox first, so a CRM outage never loses a lead:
delivery is retried with growing waits and every failure is visible."""
from __future__ import annotations

import hashlib
import hmac
import json
import time

import httpx


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class Outbox:
    def __init__(self, db, url: str = "", secret: str = ""):
        self.db, self.url, self.secret = db, url, secret

    def push(self, event: str, payload: dict) -> None:
        if self.url:
            self.db.run("INSERT INTO outbox(event,payload,next_try,created) VALUES (?,?,?,?)", (event, json.dumps(payload), time.time(), time.time()))

    async def flush(self, client: httpx.AsyncClient, now: float | None = None) -> int:
        now = now or time.time()
        sent = 0
        for row in self.db.all("SELECT * FROM outbox WHERE delivered=0 AND next_try<=? ORDER BY id LIMIT 20", (now,)):
            body = json.dumps({"event": row["event"], "data": json.loads(row["payload"]), "sent_at": now}, sort_keys=True).encode()
            try:
                resp = await client.post(self.url, content=body, headers={"Content-Type": "application/json", "X-Leadbot-Signature": sign(self.secret, body)}, timeout=10)
                resp.raise_for_status()
                self.db.run("UPDATE outbox SET delivered=1, attempts=attempts+1, last_error=NULL WHERE id=?", (row["id"],))
                sent += 1
            except Exception as exc:
                wait = min(30 * 2 ** row["attempts"], 3600)
                self.db.run("UPDATE outbox SET attempts=attempts+1, next_try=?, last_error=? WHERE id=?", (now + wait, f"{type(exc).__name__}: {str(exc)[:120]}", row["id"]))
        return sent

    def pending(self) -> int:
        return self.db.one("SELECT count(*) c FROM outbox WHERE delivered=0")["c"]
