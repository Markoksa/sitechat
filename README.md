# sitechat

A chat widget for any website, added with one line of code. It answers visitor questions from your own content, collects and scores leads, books calls, and hands the chat to a person when needed. You run everything from a modern dashboard. Telegram and Discord work as extra channels on the same inbox.

![landing page](docs/landing.png)

## Set up in minutes

```
pip install -r requirements.txt
python -m sitechat
```

1. Open http://localhost:8000/dashboard. The first screen asks for your business name and a password. That is all the configuration.
2. **Answers**: paste your website address. sitechat reads the page and suggests answers. Tick the ones to keep, fix the wording, save. Or start from sample answers.
3. **Widget and install**: pick a name, colour and side of the page, with a live preview. Copy the one-line snippet into your site, before `</body>`.

```html
<script src="https://your-server/widget.js" data-key="sc_..." async></script>
```

The dashboard shows a checklist and ticks the last step by itself the first time the widget loads on your site. `/demo` is a pretend customer site with the widget on it, and `/` is a landing page (hero, how it works, features, live demo, pricing) you can show clients.

![widget setup](docs/widget-demo.png)

## What it does

- **Widget**: one script, no dependencies, runs in a Shadow DOM so your site's CSS cannot break it and it cannot break your site. Mobile full screen, dark mode, keyboard friendly, remembers the visitor and the chat across reloads, suggests starter questions, shows free call times as buttons.
- **Answers**: TF-IDF matching over your FAQ. A question that is exactly one of your questions always matches. If it is not sure it says so and offers a person instead of guessing.
- **Leads**: pulls out emails and phone numbers, scores each visitor (cold, warm, hot), and shows the best leads first.
- **Booking**: offers your free times and books one when the visitor picks a number. No double bookings.
- **Handover**: when someone asks for a person, the dashboard shows an alert (badge, toast, page title). You reply in the live chat view and the visitor sees it within a few seconds, without reloading.
- **CRM**: `lead.created`, `lead.qualified`, `booking.created`, `handover.requested` and `lead.won` go to `CRM_WEBHOOK_URL`, signed with HMAC and retried with backoff.
- **Other channels**: set `TELEGRAM_BOT_TOKEN` or `DISCORD_TOKEN` and those chats land in the same inbox. `POST /api/message` lets anything else (a WhatsApp bridge, for example) talk to the bot.

![visitor chat](docs/features.png) ![dashboard](docs/dashboard.png)

## Safety

The public widget API needs your site key, has no cookies, and is rate limited per visitor and per address. Dashboard forms use CSRF tokens, passwords are stored as PBKDF2 hashes, and all visitor text is escaped. The "read my site" import refuses private network addresses unless you set `ALLOW_PRIVATE_URLS=1`.

## Tests

`pytest` runs 51 passed (FAQ matching, conversation flow, CRM outbox, dashboard and login, first-run setup, the public widget API, CORS, rate limiting, escaping, the website importer).

`e2e/browser_check.py` is a real-browser check: it starts sitechat and a separate pretend customer site on another port, then drives both with Chrome. It runs the setup wizard, imports answers from the site, chats as a visitor through the real widget (cross origin), books a call, asks for a person, replies from the dashboard and confirms the visitor sees it. It also checks the live preview, the landing page buttons, a mobile dark layout, and saves screenshots to `e2e/out/`.

## What was tested, and what was not

Tested: everything above, in the automated tests and in the real-browser run (screenshots in `docs/`). The Telegram and Discord channel code was inherited from the earlier leadbot project. It was only exercised against a local fake Telegram server there.

Not tested: real Telegram, Discord and WhatsApp servers inside sitechat, a real CRM, Docker builds, the sample pricing (the pricing section is clearly marked sample, edit `templates/landing.html`), real traffic or many visitors at once, and Safari or Firefox (Chrome only). The optional `Settings.llm` hook for an AI model is not connected to anything.

## Deploy

`docker compose up` is provided but was never built here. Put it behind HTTPS before using it on a real site, because the widget talks to your server from your visitors' browsers.

## License

MIT
