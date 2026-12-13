import asyncio, hmac, json, logging, os, re, secrets, time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from bot.utils import extract_ipa_metadata, get_file_size
from index_manager import rebuild_index, _create_missing_metadata

router = APIRouter()
log = logging.getLogger("bw_ipa_repo.admin")
PACKAGES = Path("repo/packages")
BASE = Path("repo")
PANEL = Path("admin/index.html")
COOKIE = "bw_admin_session"
attempts = defaultdict(deque)

def config():
    username = os.getenv("ADMIN_USERNAME", "admin")
    password = os.getenv("ADMIN_PASSWORD", "")
    secret = os.getenv("ADMIN_SESSION_SECRET", "")
    if not password or len(secret) < 32:
        raise HTTPException(503, "Admin is not configured: set ADMIN_PASSWORD and ADMIN_SESSION_SECRET")
    return username, password, secret

def verify_password(password: str, expected: str) -> bool:
    return hmac.compare_digest(password.encode("utf-8"), expected.encode("utf-8"))

def serializer():
    return URLSafeTimedSerializer(config()[2], salt="bw-ipa-admin-v1")


def cookie_is_secure(request: Request) -> bool:
    """Choose the cookie Secure flag from explicit config or the effective request scheme.

    Uvicorn's proxy-header support supplies the original HTTPS scheme when running
    behind a trusted reverse proxy. Set ADMIN_COOKIE_SECURE=true/false to override.
    """
    setting = os.getenv("ADMIN_COOKIE_SECURE", "auto").strip().lower()
    if setting in ("1", "true", "yes", "on"):
        return True
    if setting in ("0", "false", "no", "off"):
        return False
    return request.url.scheme.lower() == "https"

def audit(request, action, details=""):
    try:
        p = BASE / "admin_audit.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": int(time.time()), "ip": request.client.host if request.client else "", "action": action, "details": details[:250]}, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("Audit write failed")

def session(request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Authentication required")
    try:
        data = serializer().loads(token, max_age=int(os.getenv("ADMIN_SESSION_TTL", "28800")))
    except (BadSignature, SignatureExpired):
        raise HTTPException(401, "Session expired")
    if not isinstance(data, dict) or not data.get("csrf"):
        raise HTTPException(401, "Invalid session")
    return data

def admin(request: Request):
    return session(request)

def write_admin(request: Request):
    data = session(request)
    if not hmac.compare_digest(str(data["csrf"]), request.headers.get("x-csrf-token", "")):
        raise HTTPException(403, "CSRF validation failed")
    origin = request.headers.get("origin")
    host = request.headers.get("host", "")
    if origin and origin not in ("https://" + host, "http://" + host):
        raise HTTPException(403, "Invalid origin")
    return data

@router.get("/admin", include_in_schema=False)
async def page():
    if not PANEL.is_file():
        raise HTTPException(404, "Admin panel not found")
    return FileResponse(PANEL)

@router.post("/admin/api/login")
async def login(request: Request):
    body = await request.json()
    username, password, _ = config()
    ip = request.client.host if request.client else "unknown"
    q = attempts[ip]
    now = time.time()
    while q and now - q[0] > 900: q.popleft()
    if len(q) >= 8: raise HTTPException(429, "Too many attempts; try again in 15 minutes")
    if not (hmac.compare_digest(str(body.get("username", "")), username) and verify_password(str(body.get("password", "")), password)):
        q.append(now); audit(request, "login_failed")
        raise HTTPException(401, "Invalid username or password")
    q.clear()
    csrf = secrets.token_urlsafe(32)
    token = serializer().dumps({"user": username, "csrf": csrf})
    response = JSONResponse({"ok": True, "csrf": csrf, "username": username})
    response.set_cookie(COOKIE, token, httponly=True, secure=cookie_is_secure(request), samesite="strict", max_age=int(os.getenv("ADMIN_SESSION_TTL", "28800")), path="/admin")
    audit(request, "login", username)
    return response

@router.get("/admin/api/me")
async def me(data=Depends(admin)):
    return {"ok": True, "username": data["user"], "csrf": data["csrf"]}

@router.post("/admin/api/logout")
async def logout(request: Request, data=Depends(write_admin)):
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE, path="/admin", httponly=True, secure=cookie_is_secure(request), samesite="strict")
    audit(request, "logout", data["user"])
    return response

def safe_id(value):
    value = str(value or "")
    if (not value or len(value) > 240 or value in (".", "..") or "/" in value
            or "\\" in value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
            or Path(value).name != value):
        raise HTTPException(400, "Invalid app identifier")
    return value


def app_files(app_id):
    """Resolve package files by exact stem without allowing path traversal."""
    app_id = safe_id(app_id)
    ipa = next((p for p in PACKAGES.iterdir()
                if p.is_file() and p.suffix.lower() == ".ipa" and p.stem == app_id), None)
    metadata = next((p for p in PACKAGES.iterdir()
                     if p.is_file() and p.suffix.lower() == ".json" and p.stem == app_id), None)
    return ipa, metadata


def fallback_metadata(app_id, ipa=None, error=""):
    return {
        "name": ipa.stem if ipa else app_id,
        "bundleIdentifier": "",
        "developerName": "Unknown",
        "iconURL": "",
        "localizedDescription": "",
        "subtitle": "",
        "tintColor": "3c94fc",
        "category": "utilities",
        "versions": [{
            "downloadURL": f"{os.getenv('SERVER_URL', '').rstrip('/')}/repo/packages/{ipa.name}" if ipa else "",
            "size": get_file_size(ipa) if ipa else 0,
            "version": "—",
            "buildVersion": "",
            "minOSVersion": "",
        }],
        "_metadataError": error,
    }


def load_app_metadata(app_id, create=True):
    ipa, metadata_path = app_files(app_id)
    if metadata_path is None and ipa is not None and create:
        _create_missing_metadata(ipa, os.getenv("SERVER_URL", "").rstrip("/"))
        _, metadata_path = app_files(app_id)
    if metadata_path is None:
        return fallback_metadata(app_id, ipa, "Метаданные отсутствуют или не удалось извлечь Info.plist"), ipa, None
    try:
        data = json.loads(metadata_path.read_text("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("metadata root must be an object")
        return data, ipa, metadata_path
    except Exception as exc:
        log.exception("Invalid metadata for %s", app_id)
        return fallback_metadata(app_id, ipa, f"Некорректный JSON: {exc}"), ipa, metadata_path


@router.get("/admin/api/apps")
async def apps(_=Depends(admin)):
    PACKAGES.mkdir(parents=True, exist_ok=True)
    ipa_files = {p.stem: p for p in PACKAGES.iterdir()
                 if p.is_file() and p.suffix.lower() == ".ipa"}
    json_files = {p.stem: p for p in PACKAGES.iterdir()
                  if p.is_file() and p.suffix.lower() == ".json"}
    app_ids = sorted(set(ipa_files) | set(json_files), key=str.casefold)
    result = []
    for app_id in app_ids:
        ipa = ipa_files.get(app_id)
        data, ipa, metadata_path = load_app_metadata(app_id, create=True)
        versions = data.get("versions") if isinstance(data.get("versions"), list) else []
        version = versions[0] if versions and isinstance(versions[0], dict) else {}
        result.append({
            "id": app_id,
            "name": str(data.get("name") or app_id),
            "bundleIdentifier": str(data.get("bundleIdentifier") or ""),
            "version": str(version.get("version") or "—"),
            "description": str(data.get("localizedDescription") or ""),
            "ipaExists": ipa is not None,
            "ipaFile": ipa.name if ipa else "",
            "metadataExists": metadata_path is not None,
            "metadataError": str(data.get("_metadataError") or ""),
            "size": get_file_size(ipa) if ipa else 0,
        })
    return {"apps": result, "count": len(result), "ipaCount": len(ipa_files)}


@router.get("/admin/api/apps/{app_id}")
async def get_app(app_id: str, _=Depends(admin)):
    data, _, _ = load_app_metadata(safe_id(app_id), create=True)
    data.pop("_metadataError", None)
    return data


@router.put("/admin/api/apps/{app_id}")
async def update_app(app_id: str, request: Request, data=Depends(write_admin)):
    app_id = safe_id(app_id)
    body = await request.json()
    current, ipa, metadata_path = load_app_metadata(app_id, create=True)
    if ipa is None and metadata_path is None:
        raise HTTPException(404, "App not found")
    d = current
    d.pop("_metadataError", None)
    for key, source in (("name","name"),("bundleIdentifier","bundleIdentifier"),("localizedDescription","description"),("developerName","developerName"),("subtitle","subtitle"),("category","category")):
        if source in body:
            d[key] = str(body[source])[:10000]
    if not d.get("versions"):
        d["versions"] = [{}]
    for key in ("version","buildVersion"):
        if key in body:
            d["versions"][0][key] = str(body[key])[:80]
    if ipa:
        d["versions"][0]["downloadURL"] = f"{os.getenv('SERVER_URL', '').rstrip('/')}/repo/packages/{ipa.name}"
        d["versions"][0]["size"] = get_file_size(ipa)
    target = PACKAGES / (app_id + ".json")
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, indent=4, ensure_ascii=False), "utf-8")
    tmp.replace(target)
    audit(request, "app_updated", app_id + " by " + data["user"])
    return {"ok": True}


@router.post("/admin/api/apps/{app_id}/icon")
async def upload_app_icon(app_id: str, request: Request, file: UploadFile = File(...), data=Depends(write_admin)):
    app_id = safe_id(app_id)
    metadata, ipa, metadata_path = load_app_metadata(app_id, create=True)
    if metadata_path is None:
        raise HTTPException(404, "App not found")

    filename = Path(file.filename or "").name
    suffix = Path(filename).suffix.lower()
    allowed = {".png": bytes.fromhex("89504e470d0a1a0a"), ".jpg": bytes.fromhex("ffd8ff"), ".jpeg": bytes.fromhex("ffd8ff"), ".webp": b"RIFF"}
    if suffix not in allowed:
        raise HTTPException(400, "Поддерживаются PNG, JPG и WebP")
    limit = 5 * 1024 * 1024
    content = await file.read(limit + 1)
    await file.close()
    if not content or len(content) > limit:
        raise HTTPException(413, "Иконка должна быть не больше 5 МБ")
    signature_ok = content.startswith(allowed[suffix])
    if suffix == ".webp":
        signature_ok = len(content) >= 12 and content.startswith(b"RIFF") and content[8:12] == b"WEBP"
    if not signature_ok:
        raise HTTPException(400, "Файл не соответствует выбранному формату изображения")

    images = BASE / "images"
    images.mkdir(parents=True, exist_ok=True)
    target = images / (app_id + suffix)
    temporary = target.with_suffix(target.suffix + ".uploading")
    try:
        temporary.write_bytes(content)
        temporary.replace(target)
        old_icon = str(metadata.get("iconURL", ""))
        base_url = os.getenv("SERVER_URL", "").rstrip("/")
        metadata["iconURL"] = f"{base_url}/repo/images/{target.name}"
        meta_tmp = metadata_path.with_suffix(".json.tmp")
        meta_tmp.write_text(json.dumps(metadata, indent=4, ensure_ascii=False), "utf-8")
        meta_tmp.replace(metadata_path)
        if old_icon.startswith("/repo/images/"):
            old_name = Path(old_icon).name
            if old_name != target.name and old_name.startswith(app_id + "."):
                (images / old_name).unlink(missing_ok=True)
        await asyncio.to_thread(rebuild_index)
    except Exception:
        temporary.unlink(missing_ok=True)
        log.exception("Failed to update app icon: %s", app_id)
        raise HTTPException(500, "Не удалось сохранить иконку")
    audit(request, "app_icon_updated", app_id + " by " + data["user"])
    return {"ok": True, "iconURL": metadata["iconURL"]}

@router.delete("/admin/api/apps/{app_id}")
async def delete_app(app_id: str, request: Request, data=Depends(write_admin)):
    app_id = safe_id(app_id); ipa, meta = app_files(app_id)
    if meta is None and ipa is None: raise HTTPException(404, "App not found")
    if meta: meta.unlink(missing_ok=True)
    if ipa: ipa.unlink(missing_ok=True)
    audit(request, "app_deleted", app_id + " by " + data["user"])
    return {"ok": True}

@router.post("/admin/api/upload")
async def upload(request: Request, file: UploadFile = File(...), data=Depends(write_admin)):
    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".ipa") or filename == ".ipa": raise HTTPException(400, "Only IPA files are allowed")
    PACKAGES.mkdir(parents=True, exist_ok=True); target = PACKAGES / filename
    if target.exists(): raise HTTPException(409, "File already exists")
    tmp = target.with_suffix(".ipa.uploading"); total = 0; limit = int(os.getenv("ADMIN_MAX_UPLOAD_BYTES", str(2 * 1024**3)))
    try:
        with tmp.open("xb") as out:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > limit: raise HTTPException(413, "Upload exceeds configured limit")
                out.write(chunk)
        if not total: raise HTTPException(400, "Empty file")
        tmp.replace(target)
    except Exception:
        tmp.unlink(missing_ok=True); raise
    finally: await file.close()
    m = extract_ipa_metadata(target); base_url = os.getenv("SERVER_URL", "").rstrip("/")
    metadata = {"name": m.get("name", target.stem), "bundleIdentifier": m.get("bundleIdentifier", ""), "developerName": "Unknown", "iconURL": m.get("iconURL", ""), "localizedDescription": m.get("localizedDescription", ""), "subtitle": m.get("subtitle", ""), "tintColor": "3c94fc", "category": "utilities", "versions": [{"downloadURL": f"{base_url}/repo/packages/{filename}", "size": get_file_size(target), "version": m.get("version", "1.0"), "buildVersion": "1", "date": "", "localizedDescription": "", "minOSVersion": m.get("min_ios", "16.0")}]}
    metadata_path = PACKAGES / (target.stem + ".json")
    metadata_tmp = metadata_path.with_suffix(".json.tmp")
    try:
        metadata_tmp.write_text(json.dumps(metadata, indent=4, ensure_ascii=False), "utf-8")
        metadata_tmp.replace(metadata_path)
    except Exception:
        target.unlink(missing_ok=True)
        metadata_tmp.unlink(missing_ok=True)
        log.exception("Failed to write IPA metadata for %s", filename)
        raise HTTPException(500, "IPA uploaded but metadata could not be saved")

    index_refreshed = False
    try:
        await asyncio.to_thread(rebuild_index)
        index_refreshed = True
    except Exception:
        log.exception("IPA uploaded, but repository index refresh failed")

    audit(request, "ipa_uploaded", filename + " by " + data["user"])
    return {"ok": True, "filename": filename, "size": total, "indexRefreshed": index_refreshed}

@router.post("/admin/api/rebuild-index")
async def rebuild(request: Request, data=Depends(write_admin)):
    result = rebuild_index()
    audit(request, "index_rebuilt", str(result["count"]) + " apps by " + data["user"])
    base_url = os.getenv("SERVER_URL", "").rstrip("/")
    return {"ok": True, "count": result["count"], "url": base_url + "/repo/index.json"}

@router.get("/admin/api/audit")
async def audit_list(_=Depends(admin)):
    p = BASE / "admin_audit.jsonl"
    if not p.exists(): return {"entries": []}
    rows = []
    for line in p.read_text("utf-8").splitlines()[-100:]:
        try: rows.append(json.loads(line))
        except ValueError: pass
    return {"entries": list(reversed(rows))}
