"""Routes that make setup easy: first-run wizard, widget page, public widget API, demo site, FAQ import."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import importer

HERE = Path(__file__).parent
SAMPLE_FAQ = (
    ("What do you offer?", "We build custom chat assistants and automations for businesses.", "services products offer"),
    ("How much does it cost?", "Pricing depends on the project. Leave your email and we will send a quote after a short call.", "price pricing cost quote how much"),
    ("How long does setup take?", "Most customers are live the same day.", "time setup duration long"),
    ("Do you offer support?", "Yes, we answer within one business day, and chat support is included in every plan.", "support help maintenance"),
)
SAMPLE_SLOTS = ("Tue 14:00", "Wed 10:00", "Thu 16:30")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
VISITOR = re.compile(r"^[A-Za-z0-9_-]{8,48}$")


class SendIn(BaseModel):
    key: str = Field(max_length=64)
    v: str = Field(max_length=64)
    text: str = Field(max_length=2000)
    page: str | None = Field(default=None, max_length=300)


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 200_000).hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, _ = stored.split("$", 1)
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, salt), stored)


def install(app, bot, templates, staff, csrf, render, back, allow_private_urls: bool) -> None:
    db = bot.db
    hits: dict[str, deque] = defaultdict(deque)

    def limited(who: str, limit: int = 20, per: int = 60) -> bool:
        q, now = hits[who], time.time()
        while q and q[0] < now - per:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False

    def site_key() -> str:
        key = db.get("site_key")
        if not key:
            key = "sc_" + secrets.token_hex(8)
            db.put("site_key", key)
        return key

    def look() -> dict:
        return {"business": db.get("business", bot.settings.business), "color": db.get("color", "#5b5bf0"), "position": db.get("position", "right"),
                "greeting": db.get("greeting", f"Hi! Ask me anything about {db.get('business', bot.settings.business)}, or leave your email and we will get back to you.")}

    def snippet(request: Request) -> str:
        return f'<script src="{str(request.base_url).rstrip("/")}/widget.js" data-key="{site_key()}" async></script>'

    @app.get("/", response_class=HTMLResponse)
    def landing(request: Request):
        return templates.TemplateResponse(request, "landing.html", {"business": "sitechat", "key": site_key()})

    # ----- first run -----
    @app.get("/setup", response_class=HTMLResponse)
    def setup_page(request: Request):
        if request.app.state.admin_ready():
            return RedirectResponse("/login", 303)
        return render(request, "setup.html", business=look()["business"], error=None)

    @app.post("/setup", dependencies=[Depends(csrf)])
    def setup_save(request: Request, business: str = Form(""), password: str = Form(""), password2: str = Form("")):
        if request.app.state.admin_ready():
            raise HTTPException(403, "Already set up")
        if len(password) < 8 or password != password2:
            return render(request, "setup.html", 400, business=business, error="Use at least 8 characters and type the same password twice.")
        if business.strip():
            db.put("business", business.strip()[:60])
            bot.settings.business = business.strip()[:60]
        db.put("admin_hash", hash_password(password))
        request.session["staff"] = True
        return RedirectResponse("/widget?welcome=1", 303)

    # ----- the widget page: look, install, status -----
    @app.get("/widget", response_class=HTMLResponse, dependencies=[Depends(staff)])
    def widget_page(request: Request, welcome: int = 0):
        faq = db.one("SELECT count(*) c FROM faq")["c"]
        steps = [("Name and colours", True), (f"Teach it your answers ({faq} so far)", faq >= 3), ("Paste the snippet on your site", bool(db.get("widget_seen")))]
        return render(request, "widget.html", look=look(), snippet=snippet(request), steps=steps, welcome=welcome, faq=faq)

    @app.post("/widget", dependencies=[Depends(staff), Depends(csrf)])
    def widget_save(request: Request, business: str = Form(...), color: str = Form("#5b5bf0"), greeting: str = Form(""), position: str = Form("right")):
        if not COLOR.match(color) or position not in ("left", "right") or not business.strip():
            raise HTTPException(400, "Check the name, colour and position")
        db.put("business", business.strip()[:60]); db.put("color", color); db.put("position", position)
        db.put("greeting", greeting.strip()[:300] or look()["greeting"])
        bot.settings.business = business.strip()[:60]
        return back(request, "/widget", "Saved. Your site shows the new look right away.")

    # ----- public widget API (no cookies, safe to call from any site) -----
    @app.get("/widget.js")
    def widget_js():
        return Response((HERE / "static" / "widget.js").read_text(), media_type="text/javascript", headers={"Cache-Control": "public, max-age=300"})

    def check_key(key: str):
        if not hmac.compare_digest(key or "", site_key()):
            raise HTTPException(403, "Unknown site key")

    @app.get("/w/config")
    def w_config(request: Request, key: str = ""):
        check_key(key)
        origin = request.headers.get("origin") or ""
        if origin and origin.rstrip("/") != str(request.base_url).rstrip("/") and not db.get("widget_seen"):
            db.put("widget_seen", int(time.time()))
        cfg = look()
        questions = [r["question"] for r in db.all("SELECT question FROM faq ORDER BY id LIMIT 3")]
        return {**cfg, "suggestions": questions}

    @app.post("/w/send")
    def w_send(request: Request, body: SendIn):
        check_key(body.key)
        if not VISITOR.match(body.v):
            raise HTTPException(400, "Bad visitor id")
        if limited(f"v:{body.v}") or limited(f"ip:{request.client.host if request.client else '-'}", 120):
            raise HTTPException(429, "Slow down a little")
        return {"replies": bot.handle("web", body.v, body.text, None)}

    @app.get("/w/poll")
    def w_poll(key: str = "", v: str = ""):
        check_key(key)
        if not VISITOR.match(v):
            raise HTTPException(400, "Bad visitor id")
        return {"messages": bot.undelivered("web", v)}

    # ----- demo and live preview -----
    @app.get("/demo", response_class=HTMLResponse)
    def demo(request: Request, open: int = 0):
        return templates.TemplateResponse(request, "demo.html", {"snippet_src": f"{str(request.base_url).rstrip('/')}/widget.js", "key": site_key(), "business": look()["business"], "open": open, "overrides": {}})

    @app.get("/preview", response_class=HTMLResponse, dependencies=[Depends(staff)])
    def preview(request: Request, color: str = "", name: str = "", greeting: str = "", position: str = ""):
        o = {"color": color if COLOR.match(color) else "", "name": name[:60], "greeting": greeting[:300], "position": position if position in ("left", "right") else ""}
        return templates.TemplateResponse(request, "demo.html", {"snippet_src": f"{str(request.base_url).rstrip('/')}/widget.js", "key": site_key(), "business": o["name"] or look()["business"], "open": 1, "overrides": {k: v for k, v in o.items() if v}})

    # ----- teach it from a website -----
    @app.post("/faq/import", dependencies=[Depends(staff), Depends(csrf)])
    def faq_import(request: Request, url: str = Form(...)):
        try:
            target = importer.check_public(url.strip(), allow_private_urls)
            r = httpx.get(target, timeout=10, follow_redirects=True, headers={"User-Agent": "sitechat-importer"})
            r.raise_for_status()
            found = importer.parse(r.text)
        except (ValueError, httpx.HTTPError) as exc:
            return back(request, "/faq", f"Could not read that page: {exc}")
        known = {x["question"].lower() for x in db.all("SELECT question FROM faq")}
        found = [f for f in found if f["question"].lower() not in known]
        if not found:
            return back(request, "/faq", "Fetched the page but found nothing new to suggest. Add answers by hand below.")
        return render(request, "faq_import.html", found=found, url=target)

    @app.post("/faq/import/save", dependencies=[Depends(staff), Depends(csrf)])
    async def faq_import_save(request: Request):
        form = await request.form()
        added = 0
        for i in range(60):
            if form.get(f"use{i}") and form.get(f"q{i}") and form.get(f"a{i}"):
                db.run("INSERT INTO faq(question,answer,keywords) VALUES (?,?,?)", (str(form[f"q{i}"]).strip()[:200], str(form[f"a{i}"]).strip()[:600], ""))
                added += 1
        return back(request, "/faq", f"Added {added} answers. The bot uses them straight away.")

    @app.post("/faq/sample", dependencies=[Depends(staff), Depends(csrf)])
    def faq_sample(request: Request):
        for q, a, k in SAMPLE_FAQ:
            if not db.one("SELECT 1 FROM faq WHERE question=?", (q,)):
                db.run("INSERT INTO faq(question,answer,keywords) VALUES (?,?,?)", (q, a, k))
        for label in SAMPLE_SLOTS:
            db.run("INSERT OR IGNORE INTO slots(label) VALUES (?)", (label,))
        return back(request, "/widget", "Sample answers and call times added. Replace them with your own whenever you like.")

    # ----- live inbox for staff -----
    @app.get("/live", dependencies=[Depends(staff)])
    def live():
        waiting = db.all("SELECT id, COALESCE(name, email, user_ref) AS who FROM leads WHERE state='handover' ORDER BY last_user DESC")
        last = db.one("SELECT COALESCE(max(id),0) m FROM messages")["m"]
        return {"waiting": [{"id": r["id"], "who": r["who"]} for r in waiting], "last_message": last}

    @app.get("/leads/{lead_id}/feed", dependencies=[Depends(staff)])
    def feed(lead_id: int, after: int = 0):
        rows = db.all("SELECT id, sender, body, ts FROM messages WHERE lead_id=? AND id>? ORDER BY id", (lead_id, after))
        return {"messages": [{"id": r["id"], "sender": r["sender"], "body": r["body"], "ts": time.strftime("%d %b %H:%M", time.localtime(r["ts"]))} for r in rows]}
