from __future__ import annotations

import asyncio
import hmac
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from . import console

from .brain import tier

HERE = Path(__file__).parent
STATUSES = ("new", "engaged", "qualified", "booked", "handover", "won", "lost")


class MessageIn(BaseModel):
    channel: str = Field(default="webhook", pattern=r"^[a-z0-9_-]{1,20}$")
    user: str = Field(min_length=1, max_length=80)
    text: str = Field(max_length=2000)
    name: str | None = Field(default=None, max_length=80)


def create_app(bot, admin_password: str, secret_key: str, api_token: str, senders: dict | None = None, run_background: bool = True, channel_runners: list | None = None, allow_private_urls: bool = False) -> FastAPI:
    db, outbox = bot.db, bot.outbox
    senders = senders if senders is not None else {}
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.filters["tier"] = tier
    templates.env.filters["when"] = lambda ts: time.strftime("%d %b %H:%M", time.localtime(ts)) if ts else "-"

    async def background():
        async with httpx.AsyncClient() as client:
            while True:
                try:
                    for lead in bot.due_followups():
                        text, send = bot.nudge_text(lead), senders.get(lead["channel"])
                        ok = False
                        if send is not None:
                            try:
                                await send(lead, text)
                                ok = True
                            except Exception as exc:
                                print(f"[followup] {lead['channel']}: {exc}")
                        bot.mark_nudged(lead, text, ok)
                    if outbox.url:
                        await outbox.flush(client)
                except Exception as exc:
                    print(f"[background] {type(exc).__name__}: {exc}")
                await asyncio.sleep(5)

    @asynccontextmanager
    async def lifespan(app):
        tasks = [asyncio.create_task(background())] if run_background else []
        tasks += [asyncio.create_task(run()) for run in (channel_runners or [])]
        yield
        for t in tasks:
            t.cancel()

    app = FastAPI(title="sitechat", lifespan=lifespan)
    app.add_middleware(SessionMiddleware, secret_key=secret_key, same_site="strict", https_only=False, max_age=86400 * 14)

    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["Content-Type"], allow_credentials=False)

    def admin_ready() -> bool:
        return bool(admin_password) or bool(db.get("admin_hash"))

    app.state.admin_ready = admin_ready

    class NeedLogin(Exception):
        pass

    @app.exception_handler(NeedLogin)
    async def _login(request, exc):
        return RedirectResponse("/login" if admin_ready() else "/setup", 303)

    def staff(request: Request):
        if not request.session.get("staff"):
            raise NeedLogin()
        return True

    async def csrf(request: Request):
        if request.method == "POST":
            form = await request.form()
            if not request.session.get("csrf") or not hmac.compare_digest(str(form.get("csrf", "")), request.session["csrf"]):
                raise HTTPException(403, "Bad form token, reload the page")

    def render(request: Request, name: str, status_code: int = 200, **ctx):
        if "csrf" not in request.session:
            request.session["csrf"] = secrets.token_urlsafe(16)
        flash = request.session.pop("flash", None)
        return templates.TemplateResponse(request, name, {"csrf": request.session["csrf"], "flash": flash, "staff": request.session.get("staff"), **ctx}, status_code=status_code)

    def back(request: Request, url: str, flash: str | None = None):
        if flash:
            request.session["flash"] = flash
        return RedirectResponse(url, 303)

    def check_token(x_token: str | None):
        if not x_token or not hmac.compare_digest(x_token, api_token):
            raise HTTPException(401, "Missing or wrong X-Token header")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # ----- channel API (WhatsApp bridges, websites, anything that can POST) -----
    @app.post("/api/message")
    def api_message(body: MessageIn, x_token: str | None = Header(None)):
        check_token(x_token)
        return {"replies": bot.handle(body.channel, body.user, body.text, body.name)}

    @app.get("/api/poll")
    def api_poll(channel: str, user: str, x_token: str | None = Header(None)):
        check_token(x_token)
        return {"messages": bot.undelivered(channel, user)}

    # ----- public chat widget -----
    @app.get("/chat")
    def chat_page():
        return RedirectResponse("/demo?open=1", 303)

    @app.post("/chat/send")
    async def chat_send(request: Request):
        data = await request.json()
        uid = request.cookies.get("lb_uid") or secrets.token_hex(8)
        replies = bot.handle("web", uid, str(data.get("text", "")), None)
        resp = JSONResponse({"replies": replies})
        resp.set_cookie("lb_uid", uid, httponly=True, samesite="strict", max_age=86400 * 30)
        return resp

    @app.get("/chat/poll")
    def chat_poll(request: Request):
        return {"messages": bot.undelivered("web", request.cookies.get("lb_uid", ""))}

    # ----- staff panel -----
    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if not admin_ready():
            return RedirectResponse("/setup", 303)
        return render(request, "login.html", error=None)

    @app.post("/login", dependencies=[Depends(csrf)])
    def login(request: Request, password: str = Form("")):
        stored = db.get("admin_hash")
        ok = bool(admin_password) and hmac.compare_digest(password.encode(), admin_password.encode())
        ok = ok or (bool(stored) and console.verify_password(password, stored))
        if not ok:
            return render(request, "login.html", 401, error="Wrong password.")
        request.session["staff"] = True
        return RedirectResponse("/dashboard", 303)

    @app.post("/logout", dependencies=[Depends(csrf)])
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", 303)

    @app.get("/dashboard", response_class=HTMLResponse, dependencies=[Depends(staff)])
    def dashboard(request: Request):
        recent = db.all("SELECT * FROM leads ORDER BY score DESC, id DESC LIMIT 8")
        faq = db.one("SELECT count(*) c FROM faq")["c"]
        todo = [t for t in (("Teach it your answers", "/faq", faq < 3), ("Put the snippet on your website", "/widget", not db.get("widget_seen"))) if t[2]]
        return render(request, "dashboard.html", f=bot.funnel(), recent=recent, pending=outbox.pending(), crm=bool(outbox.url), todo=todo)

    @app.get("/leads", response_class=HTMLResponse, dependencies=[Depends(staff)])
    def leads(request: Request, status: str = "", q: str = ""):
        sql, args = "SELECT * FROM leads WHERE 1=1", []
        if status in STATUSES:
            sql += " AND status=?"; args.append(status)
        if q.strip():
            sql += " AND (name LIKE ? OR email LIKE ? OR phone LIKE ? OR user_ref LIKE ?)"; args += [f"%{q.strip()}%"] * 4
        return render(request, "leads.html", rows=db.all(sql + " ORDER BY score DESC, id DESC LIMIT 200", args), status=status, q=q, statuses=STATUSES)

    def get_lead(lead_id: int):
        lead = bot.lead(lead_id)
        if lead is None:
            raise HTTPException(404, "No such lead")
        return lead

    @app.get("/leads/{lead_id}", response_class=HTMLResponse, dependencies=[Depends(staff)])
    def lead_page(request: Request, lead_id: int):
        lead = get_lead(lead_id)
        return render(request, "lead.html", lead=lead, messages=db.all("SELECT * FROM messages WHERE lead_id=? ORDER BY id", (lead_id,)), statuses=STATUSES,
                      slot=db.one("SELECT label FROM slots WHERE taken_by=?", (lead_id,)))

    @app.post("/leads/{lead_id}/reply", dependencies=[Depends(staff), Depends(csrf)])
    async def reply(request: Request, lead_id: int, text: str = Form(...)):
        lead = get_lead(lead_id)
        text = text.strip()
        if not text:
            raise HTTPException(400, "Write something first")
        send = senders.get(lead["channel"])
        delivered = False
        if send is not None:
            try:
                await send(lead, text)
                delivered = True
            except Exception:
                delivered = False
        bot.log(lead_id, "human", text, delivered=int(delivered))
        db.run("UPDATE leads SET last_bot=? WHERE id=?", (time.time(), lead_id))
        if lead["state"] == "chat":
            bot.set_state(lead_id, state="handover", status="handover")
        note = "Sent." if delivered else ("Sent. The visitor sees it within a few seconds." if lead["channel"] == "web" else ("Saved, but could NOT be delivered." if send is not None else "Saved. This channel picks it up the next time the customer's app checks in."))
        return back(request, f"/leads/{lead_id}", note)

    @app.post("/leads/{lead_id}/status", dependencies=[Depends(staff), Depends(csrf)])
    def set_status(request: Request, lead_id: int, status: str = Form(...)):
        get_lead(lead_id)
        if status not in STATUSES:
            raise HTTPException(400, "Unknown status")
        bot.set_state(lead_id, status=status)
        if status == "won":
            bot.event("lead.won", bot.lead(lead_id))
        return back(request, f"/leads/{lead_id}", f"Status: {status}")

    @app.post("/leads/{lead_id}/bot", dependencies=[Depends(staff), Depends(csrf)])
    def give_back(request: Request, lead_id: int):
        get_lead(lead_id)
        bot.return_to_bot(lead_id)
        return back(request, f"/leads/{lead_id}", "The bot answers this customer again.")

    @app.post("/leads/{lead_id}/note", dependencies=[Depends(staff), Depends(csrf)])
    def note(request: Request, lead_id: int, note: str = Form("")):
        get_lead(lead_id)
        bot.set_state(lead_id, note=note.strip()[:1000] or None)
        return back(request, f"/leads/{lead_id}", "Note saved.")

    @app.get("/faq", response_class=HTMLResponse, dependencies=[Depends(staff)])
    def faq(request: Request):
        return render(request, "faq.html", rows=db.all("SELECT * FROM faq ORDER BY id"), slots=db.all("SELECT * FROM slots ORDER BY id"))

    @app.post("/faq", dependencies=[Depends(staff), Depends(csrf)])
    def faq_add(request: Request, question: str = Form(...), answer: str = Form(...), keywords: str = Form("")):
        if not question.strip() or not answer.strip():
            raise HTTPException(400, "Question and answer are required")
        db.run("INSERT INTO faq(question,answer,keywords) VALUES (?,?,?)", (question.strip(), answer.strip(), keywords.strip()))
        return back(request, "/faq", "Answer added. The bot uses it straight away.")

    @app.post("/faq/{fid}/delete", dependencies=[Depends(staff), Depends(csrf)])
    def faq_delete(request: Request, fid: int):
        if db.run("DELETE FROM faq WHERE id=?", (fid,)).rowcount == 0:
            raise HTTPException(404, "No such answer")
        return back(request, "/faq", "Deleted.")

    @app.post("/slots", dependencies=[Depends(staff), Depends(csrf)])
    def slot_add(request: Request, label: str = Form(...)):
        label = label.strip()
        if not label:
            raise HTTPException(400, "Give the time a label, e.g. Tue 14:00")
        try:
            db.run("INSERT INTO slots(label) VALUES (?)", (label,))
        except Exception:
            return back(request, "/faq", "That time already exists.")
        return back(request, "/faq", "Time added.")

    @app.post("/slots/{sid}/delete", dependencies=[Depends(staff), Depends(csrf)])
    def slot_delete(request: Request, sid: int):
        row = db.one("SELECT * FROM slots WHERE id=?", (sid,))
        if row is None:
            raise HTTPException(404, "No such time")
        if row["taken_by"]:
            return back(request, "/faq", "That time is booked, it cannot be removed.")
        db.run("DELETE FROM slots WHERE id=?", (sid,))
        return back(request, "/faq", "Removed.")

    console.install(app, bot, templates, staff, csrf, render, back, allow_private_urls)
    return app
