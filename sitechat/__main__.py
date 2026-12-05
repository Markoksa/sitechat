import os
import secrets
from pathlib import Path

import uvicorn

from .app import create_app
from .brain import tier  # noqa: F401
from .channels import TelegramChannel, make_discord_client
from .conversation import Bot, Settings
from .crm import Outbox
from .db import Database


def secret_file(db_path: str, name: str, env: str) -> str:
    if os.environ.get(env):
        return os.environ[env]
    path = Path(f"{db_path}.{name}")
    if not path.exists():
        path.write_text(secrets.token_urlsafe(18))
        path.chmod(0o600)
    return path.read_text().strip()


def main():
    db_path = os.environ.get("DATABASE_PATH", "sitechat.db")
    db = Database(db_path)
    outbox = Outbox(db, os.environ.get("CRM_WEBHOOK_URL", ""), os.environ.get("CRM_WEBHOOK_SECRET", ""))
    bot = Bot(db, outbox, Settings(business=db.get("business") or os.environ.get("BUSINESS_NAME", "our team")))
    senders = {}
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    dc_token = os.environ.get("DISCORD_TOKEN")
    telegram = TelegramChannel(tg_token, bot, os.environ.get("TELEGRAM_API_URL", "https://api.telegram.org")) if tg_token else None
    discord_client = make_discord_client(bot, {int(x) for x in os.environ.get("DISCORD_GUILD_IDS", "").split(",") if x.strip()} or None) if dc_token else None
    if telegram:
        senders["telegram"] = telegram.deliver
    if discord_client:
        senders["discord"] = discord_client.deliver
    runners = ([telegram.run] if telegram else []) + ([lambda: discord_client.start(dc_token)] if discord_client else [])
    app = create_app(bot, os.environ.get("ADMIN_PASSWORD", ""), secret_file(db_path, "secret", "SECRET_KEY"), secret_file(db_path, "token", "API_TOKEN"), senders, channel_runners=runners, allow_private_urls=os.environ.get("ALLOW_PRIVATE_URLS") == "1")
    print(f"sitechat is running. Open http://localhost:{os.environ.get('PORT', '8000')} to finish setup.")
    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
