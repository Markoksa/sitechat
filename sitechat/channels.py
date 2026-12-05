from __future__ import annotations

import asyncio

import httpx


class TelegramChannel:
    """Long-polls Telegram and talks to the shared Bot engine. Group chats are ignored."""

    def __init__(self, token: str, bot, base_url: str = "https://api.telegram.org", client: httpx.AsyncClient | None = None):
        self.base = f"{base_url.rstrip('/')}/bot{token}"
        self.bot, self.client, self.offset = bot, client or httpx.AsyncClient(), 0

    async def call(self, method: str, **params):
        resp = await self.client.post(f"{self.base}/{method}", json=params, timeout=params.get("timeout", 0) + 15)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(data.get("description", "telegram error"))
        return data["result"]

    async def send(self, chat_id, text: str) -> None:
        await self.call("sendMessage", chat_id=chat_id, text=text)

    async def deliver(self, lead, text: str) -> None:
        await self.send(lead["user_ref"], text)

    async def handle_update(self, update: dict) -> None:
        msg = update.get("message") or {}
        if msg.get("chat", {}).get("type") != "private" or not msg.get("text"):
            return
        text = msg["text"]
        if text.startswith("/start"):
            text = "hi"
        for reply in self.bot.handle("telegram", str(msg["chat"]["id"]), text, (msg.get("from") or {}).get("first_name")):
            await self.send(msg["chat"]["id"], reply)

    async def run(self) -> None:
        delay = 1
        while True:
            try:
                for update in await self.call("getUpdates", offset=self.offset, timeout=25):
                    self.offset = update["update_id"] + 1
                    try:
                        await self.handle_update(update)
                    except Exception as exc:
                        print(f"[telegram] update failed: {type(exc).__name__}: {exc}")
                delay = 1
                await asyncio.sleep(0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[telegram] polling error: {type(exc).__name__}: {exc}; retry in {delay}s")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)


def make_discord_client(bot, allowed_guilds: set[int] | None = None):
    """Answers direct messages, and mentions inside the allowed servers."""
    import discord

    intents = discord.Intents.default()
    intents.message_content = True

    class LeadClient(discord.Client):
        async def deliver(self, lead, text: str) -> None:
            user = await self.fetch_user(int(lead["user_ref"]))
            await user.send(text)

        async def on_message(self, message):
            if message.author.bot:
                return
            if message.guild is not None:
                if allowed_guilds is not None and message.guild.id not in allowed_guilds:
                    return
                if self.user not in message.mentions:
                    return
            text = message.content.replace(f"<@{self.user.id}>", "").strip() or "hi"
            for reply in bot.handle("discord", str(message.author.id), text, message.author.display_name):
                await message.channel.send(reply)

    return LeadClient(intents=intents)
