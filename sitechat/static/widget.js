(function () {
  var tag = document.currentScript;
  if (!tag || window.__sitechat) return;
  window.__sitechat = true;
  var base = new URL(tag.src).origin;
  var key = tag.getAttribute("data-key") || "";
  var store = window.localStorage;
  var vid = store.getItem("sc_v");
  if (!vid) {
    vid = "v" + Array.from(crypto.getRandomValues(new Uint8Array(12))).map(function (b) { return b.toString(16).padStart(2, "0"); }).join("");
    store.setItem("sc_v", vid);
  }
  var history = [];
  try { history = JSON.parse(store.getItem("sc_h") || "[]"); } catch (e) {}
  var cfg = {}, open = false, unread = 0, chipsGone = history.length > 0;

  function api(path, body) {
    var opts = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
    return fetch(base + path, opts).then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); });
  }
  function el(name, cls, text) {
    var n = document.createElement(name);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  var host = el("div");
  host.style.cssText = "all:initial;position:fixed;z-index:2147483000;bottom:0;right:0;left:0;height:0;pointer-events:none";
  var root = host.attachShadow({ mode: "open" });
  var css = el("style");
  css.textContent = [
    ":host{--c:#5b5bf0;--bg:#fff;--ink:#171a21;--soft:#eef0fb;--line:#e5e8f0;--muted:#6a7183}",
    "@media (prefers-color-scheme:dark){:host{--bg:#171a24;--ink:#e8eaf2;--soft:#242843;--line:#2c3145;--muted:#98a0b5}}",
    "*{box-sizing:border-box;font-family:Inter,ui-sans-serif,system-ui,-apple-system,'Segoe UI',sans-serif}",
    ".fab{pointer-events:auto;position:fixed;bottom:20px;width:58px;height:58px;border-radius:50%;border:0;background:var(--c);color:#fff;cursor:pointer;box-shadow:0 6px 24px rgba(0,0,0,.28);display:flex;align-items:center;justify-content:center;transition:transform .15s}",
    ".fab:hover{transform:scale(1.07)}.fab svg{width:26px;height:26px;fill:#fff}",
    ".badge{position:absolute;top:-2px;right:-2px;background:#e5484d;color:#fff;border-radius:99px;min-width:20px;height:20px;font-size:12px;font-weight:700;display:none;align-items:center;justify-content:center;padding:0 5px}",
    ".panel{pointer-events:auto;position:fixed;bottom:92px;width:370px;height:min(560px,calc(100vh - 116px));background:var(--bg);color:var(--ink);border:1px solid var(--line);border-radius:18px;box-shadow:0 16px 48px rgba(0,0,0,.28);display:none;flex-direction:column;overflow:hidden;font-size:14.5px}",
    ".panel.on{display:flex;animation:pop .18s ease-out}@keyframes pop{from{opacity:0;transform:translateY(10px) scale(.98)}}",
    ".head{background:var(--c);color:#fff;padding:16px 18px;display:flex;align-items:center;gap:10px}",
    ".head b{font-size:16px;display:block}.head small{opacity:.85;font-size:12px}.head .x{margin-left:auto;background:none;border:0;color:#fff;font-size:22px;cursor:pointer;line-height:1}",
    ".dot{width:9px;height:9px;border-radius:50%;background:#4ade80;display:inline-block;margin-right:5px}",
    ".log{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:8px;background:var(--bg)}",
    ".m{max-width:84%;padding:9px 13px;border-radius:16px;white-space:pre-wrap;word-wrap:break-word;line-height:1.45}",
    ".m.b,.m.h{background:var(--soft);border-bottom-left-radius:4px;align-self:flex-start}.m.h{border-left:3px solid #12a671}",
    ".m.u{background:var(--c);color:#fff;border-bottom-right-radius:4px;align-self:flex-end}",
    ".who{font-size:11px;color:var(--muted);margin:2px 4px -4px}",
    ".chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:2px}",
    ".chip{background:var(--bg);border:1px solid var(--c);color:var(--c);border-radius:99px;padding:6px 12px;font-size:13px;cursor:pointer}.chip:hover{background:var(--c);color:#fff}",
    ".typing{align-self:flex-start;background:var(--soft);padding:11px 14px;border-radius:16px;display:flex;gap:4px}",
    ".typing i{width:6px;height:6px;border-radius:50%;background:var(--muted);animation:b 1s infinite}.typing i:nth-child(2){animation-delay:.15s}.typing i:nth-child(3){animation-delay:.3s}@keyframes b{50%{transform:translateY(-4px);opacity:.4}}",
    "form{display:flex;gap:8px;padding:12px;border-top:1px solid var(--line);background:var(--bg)}",
    "input{flex:1;border:1px solid var(--line);background:var(--bg);color:var(--ink);border-radius:12px;padding:10px 12px;font-size:14.5px;min-width:0}input:focus{outline:2px solid var(--c);border-color:transparent}",
    "form button{background:var(--c);color:#fff;border:0;border-radius:12px;padding:0 16px;font-weight:600;cursor:pointer;font-size:14px}",
    ".pw{padding:0 0 8px;text-align:center;font-size:11px;color:var(--muted)}",
    ".left .fab{left:20px}.left .panel{left:20px}.right .fab{right:20px}.right .panel{right:20px}",
    "@media (max-width:480px){.panel.on~.fab{display:none}.right .panel,.left .panel,.panel{inset:0;width:auto;height:auto;border-radius:0;border:0}.fab{bottom:14px}.right .fab{right:14px}.left .fab{left:14px}}"
  ].join("\n");
  root.appendChild(css);

  var wrap = el("div", "right");
  var fab = el("button", "fab");
  fab.setAttribute("aria-label", "Open chat");
  fab.innerHTML = '<svg viewBox="0 0 24 24"><path d="M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/></svg>';
  var badge = el("span", "badge");
  fab.appendChild(badge);
  var panel = el("div", "panel");
  panel.setAttribute("role", "dialog");
  var head = el("div", "head");
  var title = el("div");
  var nameEl = el("b"), sub = el("small");
  sub.innerHTML = '<span class="dot"></span>Online, replies in a moment';
  title.appendChild(nameEl); title.appendChild(sub);
  var close = el("button", "x", "\u00d7");
  close.setAttribute("aria-label", "Close chat");
  head.appendChild(title); head.appendChild(close);
  var log = el("div", "log");
  var form = el("form");
  var input = el("input");
  input.placeholder = "Write a message";
  input.maxLength = 2000;
  input.autocomplete = "off";
  var send = el("button", null, "Send");
  send.type = "submit";
  form.appendChild(input); form.appendChild(send);
  panel.appendChild(head); panel.appendChild(log); panel.appendChild(form);
  wrap.appendChild(panel); wrap.appendChild(fab);
  root.appendChild(wrap);
  document.body.appendChild(host);

  function save() { store.setItem("sc_h", JSON.stringify(history.slice(-60))); }
  function scroll() { log.scrollTop = log.scrollHeight; }
  function bubble(kind, text) {
    if (kind === "h") log.appendChild(el("div", "who", "Team"));
    var m = el("div", "m " + kind, text);
    log.appendChild(m);
    var slots = kind === "b" ? text.split("\n").filter(function (l) { return /^\d+\.\s/.test(l); }) : [];
    if (slots.length) {
      var chips = el("div", "chips");
      slots.forEach(function (l) {
        var b = el("button", "chip", l);
        b.type = "button";
        b.onclick = function () { chips.remove(); say(l.split(".")[0]); };
        chips.appendChild(b);
      });
      log.appendChild(chips);
    }
    scroll();
  }
  function add(kind, text, fresh) {
    history.push({ k: kind, t: text });
    save();
    bubble(kind, text);
    if (fresh && !open && kind !== "u") { unread += 1; badge.textContent = unread; badge.style.display = "flex"; }
  }
  function typing(on) {
    var t = log.querySelector(".typing");
    if (t) t.remove();
    if (on) { var n = el("div", "typing"); n.innerHTML = "<i></i><i></i><i></i>"; log.appendChild(n); scroll(); }
  }
  function clearChips() { chipsGone = true; var c = log.querySelector(".suggest"); if (c) c.remove(); }

  function say(text) {
    text = text.trim();
    if (!text) return;
    clearChips();
    add("u", text);
    typing(true);
    api("/w/send", { key: key, v: vid, text: text, page: location.href.slice(0, 300) }).then(function (r) {
      var i = 0;
      (function next() {
        typing(false);
        if (i >= r.replies.length) return;
        add("b", r.replies[i++], true);
        if (i < r.replies.length) { typing(true); setTimeout(next, 500); }
      })();
    }).catch(function () {
      typing(false);
      add("b", "Sorry, I could not reach the server. Please try again in a moment.");
    });
  }

  function poll() {
    if (!history.length) return;
    api("/w/poll?key=" + encodeURIComponent(key) + "&v=" + vid).then(function (r) {
      r.messages.forEach(function (m) { add("h", m, true); });
    }).catch(function () {});
  }
  setInterval(function () { if (open) poll(); }, 3000);
  setInterval(function () { if (!open) poll(); }, 12000);

  function toggle(state) {
    open = state;
    panel.classList.toggle("on", open);
    if (open) { unread = 0; badge.style.display = "none"; scroll(); setTimeout(function () { input.focus(); }, 60); poll(); }
  }
  fab.onclick = function () { toggle(!open); };
  close.onclick = function () { toggle(false); };
  panel.addEventListener("keydown", function (e) { if (e.key === "Escape") toggle(false); });
  form.onsubmit = function (e) { e.preventDefault(); var v = input.value; input.value = ""; say(v); };

  function ov(name, fallback) { var v = tag.getAttribute("data-" + name); return v == null || v === "" ? fallback : v; }
  api("/w/config?key=" + encodeURIComponent(key)).then(function (c) {
    cfg = c;
    var color = ov("color", c.color);
    host.style.setProperty("--c", /^#[0-9a-f]{6}$/i.test(color) ? color : "#5b5bf0");
    wrap.className = ov("position", c.position) === "left" ? "left" : "right";
    nameEl.textContent = ov("name", c.business);
    history.forEach(function (m) { bubble(m.k, m.t); });
    if (!history.length) {
      log.appendChild(el("div", "m b", ov("greeting", c.greeting)));
      if (c.suggestions && c.suggestions.length) {
        var chips = el("div", "chips suggest");
        c.suggestions.forEach(function (q) {
          var b = el("button", "chip", q);
          b.type = "button";
          b.onclick = function () { say(q); };
          chips.appendChild(b);
        });
        log.appendChild(chips);
      }
    }
    window.addEventListener("sitechat:say", function (e) { toggle(true); say(String(e.detail)); });
    if (tag.hasAttribute("data-open")) toggle(true);
  }).catch(function () { host.remove(); });
})();
