"""Aurore : lit les vidéos de vos chaînes Telegram et les diffuse dans une interface de streaming.

Le serveur se connecte à Telegram avec VOTRE compte (MTProto, via Telethon),
liste les vidéos des chaînes que vous ajoutez, et les envoie au navigateur
morceau par morceau (requêtes HTTP Range), ce qui permet d'avancer et de
reculer dans la vidéo sans la télécharger en entier.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from telethon import TelegramClient, functions, types
from telethon.errors import RPCError, SessionPasswordNeededError
from telethon.sessions import StringSession
from telethon.tl.types import InputMessagesFilterVideo

API_ID = int(os.environ.get("TG_API_ID", "0"))
API_HASH = os.environ.get("TG_API_HASH", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
# Optionnel : rendre tout le site privé (identifiant + mot de passe demandés à tous)
SITE_USER = os.environ.get("SITE_USER", "aurore")
SITE_PASSWORD = os.environ.get("SITE_PASSWORD", "")
VIDEOS_PER_CHANNEL = int(os.environ.get("VIDEOS_PER_CHANNEL", "200"))
CACHE_SECONDS = int(os.environ.get("CATALOG_CACHE_SECONDS", "300"))

# Sources gratuites et légales : collections de films du domaine public d'Internet Archive.
# Format : identifiant_collection=Titre affiché, séparés par des virgules. Vide = désactivé.
FREE_SOURCES = os.environ.get(
    "FREE_SOURCES",
    "feature_films=Domaine public · Films,Film_Noir=Domaine public · Films noirs,SciFi_Horror=Domaine public · SF et épouvante",
)
FREE_PER_SOURCE = int(os.environ.get("FREE_PER_SOURCE", "40"))
IA = "https://archive.org"
_ia_files: dict[str, str] = {}

DATA = Path(os.environ.get("DATA_DIR", "/data"))
DATA.mkdir(parents=True, exist_ok=True)
THUMBS = DATA / "thumbs"
THUMBS.mkdir(exist_ok=True)
CHANNELS_FILE = DATA / "channels.json"
STATIC = Path(__file__).parent / "static"

CHUNK = 512 * 1024  # taille de bloc maximale acceptée par Telegram

SESSION_FILE = DATA / "session.txt"
TG_ENABLED = bool(API_ID and API_HASH)


def _session_str() -> str:
    env = os.environ.get("TG_SESSION", "").strip()
    if env:
        return env
    try:
        return SESSION_FILE.read_text().strip()
    except FileNotFoundError:
        return ""


client = TelegramClient(StringSession(_session_str()), API_ID or 1, API_HASH or "x")
TG = {"ok": False, "me": "", "phone": "", "hash": ""}
CONFIG_TAG = "#aurore-config"

# ---------- administration ----------
SECRET_FILE = DATA / "secret.key"
if os.environ.get("SECRET_KEY"):
    _key = os.environ["SECRET_KEY"].encode()
else:
    if not SECRET_FILE.exists():
        SECRET_FILE.write_bytes(secrets.token_bytes(32))
    _key = SECRET_FILE.read_bytes()
# Changer ADMIN_PASSWORD déconnecte toutes les sessions administrateur existantes
SECRET = _key + ADMIN_PASSWORD.encode()
COOKIE = "aurore_admin"
_attempts: dict[str, list[float]] = {}


def _sign(exp: str) -> str:
    return hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest()


def make_token() -> str:
    exp = str(int(time.time()) + 30 * 86400)
    return f"{exp}.{_sign(exp)}"


def is_admin(request: Request) -> bool:
    if not ADMIN_PASSWORD:
        return False
    exp, _, sig = request.cookies.get(COOKIE, "").partition(".")
    return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, _sign(exp))


def require_admin(request: Request) -> None:
    if not is_admin(request):
        raise HTTPException(403, "Réservé à l'administrateur.")


def public_channel(c: dict) -> dict:
    # Ne jamais exposer les liens d'invitation des chaînes privées
    return {"key": c["key"], "title": c["title"], "username": c.get("username")}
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


# Les hébergeurs gratuits effacent leurs fichiers à chaque redémarrage : la liste des chaînes
# est donc aussi gardée dans vos « Messages enregistrés » Telegram, et relue au démarrage.
async def _config_msg():
    async for m in client.iter_messages("me", search=CONFIG_TAG, limit=10):
        if (m.message or "").startswith(CONFIG_TAG):
            return m
    return None


async def tg_load_channels() -> None:
    m = await _config_msg()
    if m:
        try:
            save_channels(json.loads(m.message[len(CONFIG_TAG):]))
        except ValueError:
            pass


async def tg_save_channels(chs: list[dict]) -> None:
    save_channels(chs)
    text = CONFIG_TAG + "\n" + json.dumps(chs, ensure_ascii=False)
    try:
        m = await _config_msg()
        if m:
            await client.edit_message("me", m, text)
        else:
            await client.send_message("me", text)
    except RPCError as e:
        print(f"[aurore] sauvegarde Telegram impossible : {e}")


async def tg_ready() -> None:
    me = await client.get_me()
    TG.update(ok=True, me=me.first_name or me.username or "")
    await tg_load_channels()
    print(f"[aurore] connecté à Telegram en tant que {TG['me']}")


def require_tg() -> None:
    if not TG["ok"]:
        raise HTTPException(503, "Telegram n'est pas encore connecté (Administration > Connecter Telegram).")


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


def free_channels() -> list[dict]:
    out = []
    for part in FREE_SOURCES.split(","):
        coll, _, title = part.partition("=")
        coll = coll.strip()
        if re.match(r"^[\w.-]+$", coll):
            out.append({"key": "ia-" + coll, "title": title.strip() or coll, "free": True, "collection": coll})
    return out


def _clean(text) -> str:
    if isinstance(text, list):
        text = " ".join(map(str, text))
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"\s+", " ", text).strip()[:600]


async def build_free(http: httpx.AsyncClient) -> list[dict]:
    items = []
    for ch in free_channels():
        try:
            r = await http.get(f"{IA}/advancedsearch.php", params={
                "q": f"collection:({ch['collection']}) AND mediatype:(movies)",
                "fl[]": ["identifier", "title", "description", "year", "downloads"],
                "sort[]": "downloads desc", "rows": FREE_PER_SOURCE, "output": "json"})
            r.raise_for_status()
            for d in r.json().get("response", {}).get("docs", []):
                ident = d.get("identifier")
                if not ident or not re.match(r"^[\w.-]+$", ident):
                    continue
                title = _clean(d.get("title")) or ident
                year = str(d.get("year") or "")[:4]
                items.append({
                    "id": f"ia:{ident}", "channel": ch["key"], "channelTitle": ch["title"], "msg": 0,
                    "title": title[:90], "text": _clean(d.get("description")), "duration": 0, "size": 0,
                    "mime": "video/mp4", "date": f"{year}-01-01" if year.isdigit() else None,
                    "year": year if year.isdigit() else "", "views": int(d.get("downloads") or 0),
                    "hasThumb": True, "thumb": f"{IA}/services/img/{ident}", "src": f"/api/ia/{ident}",
                    "source": f"{IA}/details/{ident}",
                })
        except (httpx.HTTPError, ValueError) as e:
            print(f"[aurore] source gratuite {ch['collection']} indisponible : {e}")
    return items


async def build_catalog() -> list[dict]:
    items = []
    if FREE_SOURCES.strip():
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as http:
            free = await build_free(http)
    else:
        free = []
    for ch in (load_channels() if TG["ok"] else []):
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
    return items + free  # vos chaînes d'abord, puis les films libres


async def catalog(force=False) -> list[dict]:
    async with _lock:
        if force or time.time() - _catalog["at"] > CACHE_SECONDS:
            _catalog["items"] = await build_catalog()
            _catalog["at"] = time.time()
        return _catalog["items"]


async def get_msg(chan_key: str, msg_id: int):
    require_tg()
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
    if TG_ENABLED:
        try:
            await client.connect()
            if await client.is_user_authorized():
                await tg_ready()
            else:
                print("[aurore] Telegram pas encore connecté : ouvrez Administration sur le site.")
        except (RPCError, OSError) as e:
            print(f"[aurore] connexion Telegram impossible : {e}")
    else:
        print("[aurore] TG_API_ID / TG_API_HASH absents : seuls les films libres sont affichés.")
    yield
    if TG_ENABLED:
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
async def api_catalog(request: Request, refresh: int = 0):
    admin = is_admin(request)
    chans = [public_channel(c) for c in load_channels()] if TG["ok"] else []
    chans += [{"key": c["key"], "title": c["title"], "free": True} for c in free_channels()]
    return {"admin": admin, "channels": chans,
            "items": await catalog(force=bool(refresh) and admin)}


@app.post("/api/admin/login")
async def api_login(request: Request):
    if not ADMIN_PASSWORD:
        raise HTTPException(503, "ADMIN_PASSWORD n'est pas défini dans le fichier .env.")
    ip = request.client.host if request.client else "?"
    now = time.time()
    recent = [t for t in _attempts.get(ip, []) if now - t < 600]
    if len(recent) >= 5:
        raise HTTPException(429, "Trop d'essais. Réessayez dans 10 minutes.")
    body = await request.json()
    if not hmac.compare_digest(str(body.get("password", "")).encode(), ADMIN_PASSWORD.encode()):
        _attempts[ip] = recent + [now]
        await asyncio.sleep(1)
        raise HTTPException(401, "Mot de passe incorrect.")
    _attempts.pop(ip, None)
    resp = JSONResponse({"ok": True})
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(COOKIE, make_token(), max_age=30 * 86400, httponly=True, samesite="strict", secure=secure)
    return resp


@app.get("/api/admin/tg")
async def api_tg_status(request: Request):
    require_admin(request)
    return {"enabled": TG_ENABLED, "connected": TG["ok"], "me": TG["me"]}


@app.post("/api/admin/tg/code")
async def api_tg_code(request: Request):
    require_admin(request)
    if not TG_ENABLED:
        raise HTTPException(400, "Ajoutez d'abord TG_API_ID et TG_API_HASH dans les réglages de l'hébergeur.")
    phone = re.sub(r"[^\d+]", "", str((await request.json()).get("phone", "")))
    if len(phone) < 8:
        raise HTTPException(400, "Numéro invalide. Format international, par exemple +22670000000.")
    if not client.is_connected():
        await client.connect()
    try:
        sent = await client.send_code_request(phone)
    except RPCError as e:
        raise HTTPException(400, f"Telegram refuse l'envoi du code ({e.__class__.__name__}).")
    TG.update(phone=phone, hash=sent.phone_code_hash)
    return {"ok": True}


@app.post("/api/admin/tg/signin")
async def api_tg_signin(request: Request):
    require_admin(request)
    body = await request.json()
    code, pw = str(body.get("code", "")).strip(), str(body.get("password", ""))
    try:
        if code:
            try:
                await client.sign_in(TG["phone"], code, phone_code_hash=TG["hash"])
            except SessionPasswordNeededError:
                if not pw:
                    return {"needPassword": True}
                await client.sign_in(password=pw)
        elif pw:
            await client.sign_in(password=pw)
        else:
            raise HTTPException(400, "Entrez le code reçu dans Telegram.")
    except SessionPasswordNeededError:
        return {"needPassword": True}
    except RPCError as e:
        raise HTTPException(400, f"Connexion refusée ({e.__class__.__name__}). Vérifiez le code ou le mot de passe.")
    session = StringSession.save(client.session)
    try:
        SESSION_FILE.write_text(session)
    except OSError:
        pass
    await tg_ready()
    await catalog(force=True)
    return {"ok": True, "me": TG["me"], "session": session}


@app.post("/api/admin/logout")
async def api_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@app.get("/api/channels")
async def api_channels(request: Request):
    require_admin(request)
    require_tg()
    return load_channels()


@app.post("/api/channels")
async def api_add_channel(request: Request):
    require_admin(request)
    require_tg()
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
    if not (entity.creator or entity.admin_rights):
        raise HTTPException(403, "Seules les chaînes dont votre compte Telegram est créateur ou administrateur peuvent être publiées.")
    chs = load_channels()
    key = str(entity.id)
    if any(c["key"] == key for c in chs):
        raise HTTPException(409, "Cette chaîne est déjà dans la liste.")
    chs.append({"key": key, "id": int(f"-100{entity.id}"), "title": entity.title,
                "username": entity.username, "link": link})
    await tg_save_channels(chs)
    await catalog(force=True)
    return chs[-1]


@app.delete("/api/channels/{key}")
async def api_del_channel(key: str, request: Request):
    require_admin(request)
    require_tg()
    chs = [c for c in load_channels() if c["key"] != key]
    await tg_save_channels(chs)
    await catalog(force=True)
    return {"ok": True}


@app.get("/api/ia/{ident}")
async def api_ia(ident: str):
    """Trouve le meilleur fichier MP4 d'un film d'Internet Archive et y redirige le lecteur."""
    if not re.match(r"^[\w.-]+$", ident):
        raise HTTPException(400)
    if ident not in _ia_files:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as http:
            try:
                r = await http.get(f"{IA}/metadata/{ident}")
                r.raise_for_status()
                files = r.json().get("files", [])
            except (httpx.HTTPError, ValueError):
                raise HTTPException(502, "Internet Archive ne répond pas.")
        rank = {"h.264": 0, "h.264 IA": 1, "MPEG4": 2, "512Kb MPEG4": 3}
        mp4 = sorted((f for f in files if str(f.get("name", "")).lower().endswith(".mp4")),
                     key=lambda f: rank.get(f.get("format"), 9))
        if not mp4:
            raise HTTPException(404, "Aucune version MP4 de ce film.")
        from urllib.parse import quote
        _ia_files[ident] = f"{IA}/download/{ident}/{quote(mp4[0]['name'])}"
    return RedirectResponse(_ia_files[ident], status_code=302)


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
