"""Aurore : lit les vidéos de vos chaînes Telegram et les diffuse dans une interface de streaming.

Le serveur se connecte à Telegram avec VOTRE compte (MTProto, via Telethon),
liste les vidéos des chaînes que vous ajoutez, et les envoie au navigateur
morceau par morceau (requêtes HTTP Range), ce qui permet d'avancer et de
reculer dans la vidéo sans la télécharger en entier.
"""
import asyncio
import base64
import json
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from telethon import TelegramClient, functions, types
from telethon.errors import RPCError
from telethon.tl.types import InputMessagesFilterVideo

API_ID = int(os.environ.get("TG_API_ID", "0"))
API_HASH = os.environ.get("TG_API_HASH", "")
SITE_USER = os.environ.get("SITE_USER", "aurore")
SITE_PASSWORD = os.environ.get("SITE_PASSWORD", "")
VIDEOS_PER_CHANNEL = int(os.environ.get("VIDEOS_PER_CHANNEL", "200"))
CACHE_SECONDS = int(os.environ.get("CATALOG_CACHE_SECONDS", "300"))

DATA = Path(os.environ.get("DATA_DIR", "/data"))
DATA.mkdir(parents=True, exist_ok=True)
THUMBS = DATA / "thumbs"
THUMBS.mkdir(exist_ok=True)
CHANNELS_FILE = DATA / "channels.json"
STATIC = Path(__file__).parent / "static"

CHUNK = 512 * 1024  # taille de bloc maximale acceptée par Telegram

client = TelegramClient(str(DATA / "aurore"), API_ID, API_HASH)
_catalog = {"at": 0.0, "items": []}
_msgs: dict[str, tuple[float, object]] = {}
_lock = asyncio.Lock()


# ---------- chaînes enregistrées ----------
def load_channels() -> list[dict]:
    try:
        return json.loads(CHANNELS_FILE.read_text("utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save_channels(chs: list[dict]) -> None:
    tmp = CHANNELS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(chs, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(CHANNELS_FILE)


async def resolve_link(link: str):
    """Accepte https://t.me/nom, t.me/nom/123, @nom, t.me/+code, t.me/joinchat/code, t.me/c/123/45."""
    s = link.strip()
    s = re.sub(r"^(https?://)?(www\.)?(t|telegram)\.(me|dog)/", "", s)
    s = s.split("?")[0].strip("/")
    m = re.match(r"^(?:\+|joinchat/)([\w-]+)", s)
    if m:  # lien d'invitation d'une chaîne privée : il faut déjà en être membre
        res = await client(functions.messages.CheckChatInviteRequest(m.group(1)))
        if isinstance(res, (types.ChatInviteAlready, types.ChatInvitePeek)):
            return res.chat
        raise HTTPException(400, "Rejoignez d'abord cette chaîne privée avec votre compte Telegram, puis réessayez.")
    m = re.match(r"^c/(\d+)", s)
    if m:
        return await client.get_entity(types.PeerChannel(int(m.group(1))))
    name = s.lstrip("@").split("/")[0]
    if not re.match(r"^[A-Za-z]\w{3,}$", name):
        raise HTTPException(400, "Lien non reconnu. Exemple : https://t.me/ma_chaine")
    return await client.get_entity(name)


# ---------- catalogue ----------
def video_title(msg) -> str:
    text = (msg.message or "").strip()
    if text:
        first = text.splitlines()[0].strip()
        return first[:90] or f"Vidéo {msg.id}"
    if msg.file and msg.file.name:
        return re.sub(r"\.[^.]+$", "", msg.file.name).replace("_", " ")[:90]
    return f"Vidéo {msg.id}"


async def build_catalog() -> list[dict]:
    items = []
    for ch in load_channels():
        try:
            entity = await client.get_entity(ch["id"])
            async for msg in client.iter_messages(entity, limit=VIDEOS_PER_CHANNEL, filter=InputMessagesFilterVideo):
                if not msg.file:
                    continue
                key = f'{ch["key"]}:{msg.id}'
                _msgs[key] = (time.time(), msg)
                items.append({
                    "id": key,
                    "channel": ch["key"],
                    "channelTitle": ch["title"],
                    "msg": msg.id,
                    "title": video_title(msg),
                    "text": (msg.message or "").strip(),
                    "duration": msg.file.duration or 0,
                    "size": msg.file.size or 0,
                    "mime": msg.file.mime_type or "video/mp4",
                    "date": msg.date.isoformat() if msg.date else None,
                    "views": msg.views or 0,
                    "hasThumb": bool(getattr(msg.document, "thumbs", None)),
                })
        except (RPCError, ValueError) as e:
            print(f"[aurore] chaîne {ch.get('title')} illisible : {e}")
    items.sort(key=lambda x: x["date"] or "", reverse=True)
    return items


async def catalog(force=False) -> list[dict]:
    async with _lock:
        if force or time.time() - _catalog["at"] > CACHE_SECONDS:
            _catalog["items"] = await build_catalog()
            _catalog["at"] = time.time()
        return _catalog["items"]


async def get_msg(chan_key: str, msg_id: int):
    key = f"{chan_key}:{msg_id}"
    hit = _msgs.get(key)
    if hit and time.time() - hit[0] < 3600:  # les références de fichier expirent, on les rafraîchit
        return hit[1]
    ch = next((c for c in load_channels() if c["key"] == chan_key), None)
    if not ch:
        raise HTTPException(404, "Chaîne inconnue")
    entity = await client.get_entity(ch["id"])
    msg = await client.get_messages(entity, ids=msg_id)
    if not msg or not msg.file:
        raise HTTPException(404, "Vidéo introuvable")
    _msgs[key] = (time.time(), msg)
    return msg


# ---------- application ----------
@asynccontextmanager
async def lifespan(app: FastAPI):
    if not API_ID or not API_HASH:
        raise SystemExit("TG_API_ID et TG_API_HASH manquent dans le fichier .env")
    await client.connect()
    if not await client.is_user_authorized():
        raise SystemExit("Session Telegram absente. Lancez d'abord : docker compose run --rm aurore python login.py")
    me = await client.get_me()
    print(f"[aurore] connecté à Telegram en tant que {me.first_name}")
    yield
    await client.disconnect()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if SITE_PASSWORD and request.url.path != "/health":
        ok = False
        h = request.headers.get("authorization", "")
        if h.startswith("Basic "):
            try:
                u, _, p = base64.b64decode(h[6:]).decode().partition(":")
                ok = secrets.compare_digest(u, SITE_USER) and secrets.compare_digest(p, SITE_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response("Authentification requise", 401, {"WWW-Authenticate": 'Basic realm="Aurore"'})
    return await call_next(request)


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/api/catalog")
async def api_catalog(refresh: int = 0):
    return {"channels": load_channels(), "items": await catalog(force=bool(refresh))}


@app.get("/api/channels")
async def api_channels():
    return load_channels()


@app.post("/api/channels")
async def api_add_channel(request: Request):
    body = await request.json()
    link = str(body.get("link", ""))[:300]
    try:
        entity = await resolve_link(link)
    except HTTPException:
        raise
    except (RPCError, ValueError) as e:
        raise HTTPException(400, f"Chaîne introuvable ou inaccessible avec votre compte ({e.__class__.__name__}).")
    if not isinstance(entity, types.Channel):
        raise HTTPException(400, "Ce lien ne mène pas à une chaîne ou un groupe.")
    chs = load_channels()
    key = str(entity.id)
    if any(c["key"] == key for c in chs):
        raise HTTPException(409, "Cette chaîne est déjà dans la liste.")
    chs.append({"key": key, "id": int(f"-100{entity.id}"), "title": entity.title,
                "username": entity.username, "link": link})
    save_channels(chs)
    await catalog(force=True)
    return chs[-1]


@app.delete("/api/channels/{key}")
async def api_del_channel(key: str):
    chs = [c for c in load_channels() if c["key"] != key]
    save_channels(chs)
    await catalog(force=True)
    return {"ok": True}


@app.get("/api/thumb/{chan}/{msg_id}")
async def api_thumb(chan: str, msg_id: int):
    if not chan.isdigit():
        raise HTTPException(400)
    path = THUMBS / f"{chan}_{msg_id}.jpg"
    if not path.exists():
        msg = await get_msg(chan, msg_id)
        try:
            out = await client.download_media(msg, file=str(path), thumb=-1)
        except (RPCError, ValueError, TypeError):
            out = None
        if not out or not path.exists():
            raise HTTPException(404, "Pas de miniature")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/stream/{chan}/{msg_id}")
async def api_stream(chan: str, msg_id: int, request: Request):
    msg = await get_msg(chan, msg_id)
    size = msg.file.size
    mime = msg.file.mime_type or "video/mp4"
    start, end = 0, size - 1
    rng = request.headers.get("range")
    status = 200
    if rng:
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        if not m:
            raise HTTPException(416)
        if m.group(1):
            start = int(m.group(1))
            if m.group(2):
                end = min(int(m.group(2)), size - 1)
        elif m.group(2):  # bytes=-N : les N derniers octets
            start = max(0, size - int(m.group(2)))
        if start >= size or start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        status = 206

    async def body():
        aligned = start - start % CHUNK  # Telegram exige des blocs alignés
        skip = start - aligned
        remaining = end - start + 1
        async for chunk in client.iter_download(msg.document, offset=aligned, request_size=CHUNK,
                                                chunk_size=CHUNK, file_size=size):
            if skip:
                chunk, skip = chunk[skip:], 0
            if len(chunk) > remaining:
                chunk = chunk[:remaining]
            remaining -= len(chunk)
            yield bytes(chunk)
            if remaining <= 0:
                break

    headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "Cache-Control": "private, max-age=3600"}
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(body(), status_code=status, media_type=mime, headers=headers)


@app.exception_handler(HTTPException)
async def http_err(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
