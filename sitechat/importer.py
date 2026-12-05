"""Turns a website page into draft FAQ entries. Standard library only."""
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlparse

HEADINGS = {"h1", "h2", "h3", "h4"}
SKIP = {"script", "style", "nav", "footer", "noscript", "svg", "form", "header"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.description = "", ""
        self.blocks = []
        self._tag, self._buf, self._skip, self._details = None, [], 0, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("name") or "").lower() == "description":
            self.description = (a.get("content") or "").strip()
        if tag in SKIP:
            self._skip += 1
        if tag in HEADINGS | {"p", "li", "summary", "title"}:
            self._tag, self._buf = tag, []

    def handle_endtag(self, tag):
        if tag in SKIP and self._skip:
            self._skip -= 1
        if tag == self._tag:
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if text:
                if tag == "title":
                    self.title = text
                elif not self._skip:
                    self.blocks.append((tag, text))
            self._tag = None

    def handle_data(self, data):
        if self._tag:
            self._buf.append(data)


def parse(html: str, limit: int = 20) -> list[dict]:
    page = Page()
    page.feed(html)
    found, seen = [], set()

    def add(q, a, kind):
        a = a.strip()
        key = re.sub(r"\W+", " ", q.lower()).strip()
        if len(a) < 25 or len(q) < 3 or key in seen:
            return
        seen.add(key)
        short = a if len(a) <= 320 else a[:320].rsplit(" ", 1)[0] + "..."
        found.append({"question": q[:140], "answer": short, "kind": kind})

    if page.description:
        add("What do you do?", page.description, "summary")
    heading, parts = None, []
    for tag, text in page.blocks + [("h1", "")]:
        if tag in HEADINGS:
            if heading and parts:
                q = heading if heading.endswith("?") else f"Tell me about {heading[0].lower() + heading[1:]}"
                add(q, " ".join(parts[:2]), "section")
            heading, parts = (text if len(text) >= 4 and tag != "h1" else None), []
        elif tag in ("p", "li") and heading and len(text) >= 20:
            parts.append(text)
    text_all = " ".join(t for _, t in page.blocks)
    emails = sorted(set(re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", text_all)))
    if emails:
        add("How can I contact you?", f"You can email us at {emails[0]}.", "contact")
    return found[:limit]


def check_public(url: str, allow_private: bool = False) -> str:
    u = urlparse(url if "//" in url else f"https://{url}")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("Enter a web address like https://example.com")
    if not allow_private:
        for info in socket.getaddrinfo(u.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise ValueError("That address points to a private network, so it was not fetched.")
    return u.geturl()
