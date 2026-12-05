import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY, channel TEXT NOT NULL, user_ref TEXT NOT NULL, name TEXT, email TEXT, phone TEXT,
  status TEXT NOT NULL DEFAULT 'new', score INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'chat',
  nudges INTEGER NOT NULL DEFAULT 0, last_user REAL, last_bot REAL, created REAL NOT NULL, note TEXT,
  UNIQUE(channel, user_ref)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id), sender TEXT NOT NULL, body TEXT NOT NULL,
  intent TEXT, ts REAL NOT NULL, delivered INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS msg_lead ON messages(lead_id, id);
CREATE TABLE IF NOT EXISTS faq (
  id INTEGER PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL, keywords TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS slots (id INTEGER PRIMARY KEY, label TEXT NOT NULL UNIQUE, taken_by INTEGER REFERENCES leads(id));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY, event TEXT NOT NULL, payload TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  next_try REAL NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, last_error TEXT, created REAL NOT NULL
);
"""


class Database:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()

    def run(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params)

    def one(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params).fetchone()

    def all(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def get(self, key, default=None):
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def put(self, key, value):
        self.run("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
