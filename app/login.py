"""Connexion à Telegram en ligne de commande (facultatif : le site propose aussi
Administration > Connecter Telegram, sans terminal).

Lancez : docker compose run --rm aurore python login.py
"""
import asyncio
import os
from pathlib import Path

from telethon import TelegramClient
from telethon.sessions import StringSession

API_ID = int(os.environ.get("TG_API_ID", "0"))
API_HASH = os.environ.get("TG_API_HASH", "")
DATA = Path(os.environ.get("DATA_DIR", "/data"))
DATA.mkdir(parents=True, exist_ok=True)


async def main():
    if not API_ID or not API_HASH:
        raise SystemExit("Renseignez TG_API_ID et TG_API_HASH dans le fichier .env (voir README).")
    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.start()
    session = client.session.save()
    (DATA / "session.txt").write_text(session)
    me = await client.get_me()
    print(f"\nConnecté en tant que {me.first_name}. Session enregistrée dans data/session.txt.")
    await client.disconnect()


asyncio.run(main())
