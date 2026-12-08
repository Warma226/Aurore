"""Connexion unique à votre compte Telegram.

Lancez : docker compose run --rm aurore python login.py
Telegram vous envoie un code dans l'application ; saisissez-le ici.
La session est enregistrée dans le dossier data/ et sert ensuite au serveur.
"""
import asyncio
import os
from pathlib import Path

from telethon import TelegramClient

API_ID = int(os.environ.get("TG_API_ID", "0"))
API_HASH = os.environ.get("TG_API_HASH", "")
DATA = Path(os.environ.get("DATA_DIR", "/data"))
DATA.mkdir(parents=True, exist_ok=True)


async def main():
    if not API_ID or not API_HASH:
        raise SystemExit("Renseignez TG_API_ID et TG_API_HASH dans le fichier .env (voir README).")
    client = TelegramClient(str(DATA / "aurore"), API_ID, API_HASH)
    await client.start()  # demande le numéro, le code, et le mot de passe 2FA s'il existe
    me = await client.get_me()
    print(f"\nConnecté en tant que {me.first_name} (@{me.username or '-'}). Vous pouvez lancer : docker compose up -d")
    await client.disconnect()


asyncio.run(main())
