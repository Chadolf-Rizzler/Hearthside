"""One-time Telethon login for the userbot: `python -m messengers.login`.

It asks for the api_id/api_hash of a Telegram application (my.telegram.org → API development tools), the account's
phone number, the login code Telegram sends, and the two-step password when the account has one. The resulting
StringSession is written to `config/settings.json` → `messengers` (mode 0600), never printed and never sent to a page.
"""


from __future__ import annotations

import asyncio
import getpass

from messengers import config


def _ask(prompt):
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("\nlogin cancelled") from None


def _login(api_id, api_hash, session):
    try:
        from telethon import TelegramClient
        from telethon.errors import SessionPasswordNeededError
        from telethon.sessions import StringSession
    except ImportError:
        raise SystemExit("telethon is not installed — run: python -m pip install telethon") from None

    async def run():
        client = TelegramClient(StringSession(session or None), api_id, api_hash)
        await client.connect()
        if not await client.is_user_authorized():
            phone = _ask("Phone number (international format, +...): ")
            if not phone:
                raise SystemExit("a phone number is required")
            await client.send_code_request(phone)
            code = _ask("Login code from Telegram: ")
            try:
                await client.sign_in(phone, code)
            except SessionPasswordNeededError:
                password = getpass.getpass("Two-step password: ")
                await client.sign_in(password=password)
        me = await client.get_me()
        saved = client.session.save()
        await client.disconnect()
        return saved, me

    return asyncio.run(run())


def main():
    credentials = config.credentials_from()
    api_id = credentials["api_id"]
    api_hash = credentials["api_hash"]
    if not api_id:
        raw = _ask("api_id (my.telegram.org → API development tools): ")
        try:
            api_id = int(raw)
        except ValueError:
            raise SystemExit("api_id must be a number") from None
    if not api_hash:
        api_hash = _ask("api_hash: ")
    if not api_id or not api_hash:
        raise SystemExit("api_id and api_hash are required")
    session, me = _login(api_id, api_hash, credentials["session"])
    config.write_credentials(api_id, api_hash, session)
    username = getattr(me, "username", "") or ""
    name = getattr(me, "first_name", "") or ""
    print(f"Signed in as {name} @{username} — the session is saved in config/settings.json.")
    print("Restart the stack (hearthside start) if Text her was already running.")


if __name__ == "__main__":
    main()
