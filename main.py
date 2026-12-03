#!/usr/bin/env python3
import asyncio
import os
import logging
import json
from dotenv import load_dotenv
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from index_manager import rebuild_index

load_dotenv()
logging.basicConfig(level=logging.INFO, format='[%(asctime)s] [%(levelname)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
logger = logging.getLogger("bw_ipa_repo")
BASE = Path("repo")
PACKAGES = BASE / "packages"
IMAGES = BASE / "images"
INDEX_HTML = Path("index/template.html")
BASE.mkdir(parents=True, exist_ok=True)
PACKAGES.mkdir(parents=True, exist_ok=True)
IMAGES.mkdir(parents=True, exist_ok=True)
app = FastAPI(title="bw_ipa_repo")

INDEX_REFRESH_SECONDS = 20 * 60
_index_refresh_task = None

async def refresh_repository_index():
    """Refresh the public AltStore-compatible index every 20 minutes."""
    while True:
        try:
            result = await asyncio.to_thread(rebuild_index)
            logger.info("Automatic repository index refresh completed: %s apps.", result["count"])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Automatic repository index refresh failed; will retry in 20 minutes.")
        await asyncio.sleep(INDEX_REFRESH_SECONDS)

@app.on_event("startup")
async def start_index_refresh():
    global _index_refresh_task
    _index_refresh_task = asyncio.create_task(refresh_repository_index())

@app.on_event("shutdown")
async def stop_index_refresh():
    if _index_refresh_task:
        _index_refresh_task.cancel()
        try:
            await _index_refresh_task
        except asyncio.CancelledError:
            pass

# Standalone browser admin; existing bot and Telegram Mini App remain integrated.
from admin_panel import router as admin_router
app.include_router(admin_router)

def check_access(tgid: int) -> bool:
    allowed = {item.strip() for item in os.getenv("ALLOWED_IDS", "").split(",") if item.strip()}
    return str(tgid) in allowed

@app.get("/", response_class=FileResponse)
async def root_index():
    if INDEX_HTML.exists(): return FileResponse(INDEX_HTML)
    return JSONResponse({"error": "index template not found"}, status_code=404)

@app.get("/repo/index.json")
async def get_index():
    p = BASE / "index.json"
    if p.exists(): return FileResponse(p)
    return JSONResponse({"error": "index.json not found"}, status_code=404)

@app.get("/repo/packages/{file_name}")
async def get_package(file_name: str):
    p = PACKAGES / file_name
    if p.is_file(): return FileResponse(p)
    return JSONResponse({"error": "file not found"}, status_code=404)

@app.get("/repo/images/{file_name}")
async def get_image(file_name: str):
    p = IMAGES / file_name
    if p.is_file(): return FileResponse(p)
    return JSONResponse({"error": "file not found"}, status_code=404)

@app.post("/upload")
async def upload_ipa(file: UploadFile = File(...)):
    # Legacy Telegram Mini App upload route retained for compatibility.
    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".ipa") or filename == ".ipa":
        return JSONResponse({"error": "Only .ipa files are allowed"}, status_code=400)
    target = PACKAGES / filename
    if target.exists(): return JSONResponse({"error": "File already exists"}, status_code=409)
    temp = target.with_suffix(".ipa.uploading")
    try:
        with temp.open("xb") as f:
            while chunk := await file.read(1024 * 1024): f.write(chunk)
        temp.replace(target)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
    logger.info("Uploaded %s", filename)
    return {"status": "ok", "saved": filename}

@app.get("/api/app/get")
async def api_get_app(app: str, tgid: int):
    if not check_access(tgid): return JSONResponse({"ok": False, "error": "Access denied"})
    file = PACKAGES / f"{app}.json"
    if not file.exists(): return JSONResponse({"ok": False, "error": "JSON not found"})
    data = json.loads(file.read_text("utf-8"))
    return JSONResponse({"ok": True, "name": data.get("name", ""),
        "description": data.get("localizedDescription", data.get("description", "")),
        "bundle": data.get("bundleIdentifier", ""),
        "version": (data.get("versions") or [{}])[0].get("version", "")})

@app.post("/api/app/update")
async def api_update_app(request: Request):
    body = await request.json()
    app_name, tgid = body.get("app"), body.get("tgid")
    if not app_name or not tgid: return JSONResponse({"ok": False, "error": "Missing params"})
    if not check_access(int(tgid)): return JSONResponse({"ok": False, "error": "Access denied"})
    file = PACKAGES / f"{app_name}.json"
    if not file.exists(): return JSONResponse({"ok": False, "error": "JSON not found"})
    data = json.loads(file.read_text("utf-8"))
    data["name"] = body.get("name", data.get("name"))
    data["localizedDescription"] = body.get("description", data.get("localizedDescription", ""))
    data["bundleIdentifier"] = body.get("bundle", data.get("bundleIdentifier"))
    if not data.get("versions"): data["versions"] = [{}]
    data["versions"][0]["version"] = body.get("version", data["versions"][0].get("version"))
    file.write_text(json.dumps(data, indent=4, ensure_ascii=False), "utf-8")
    return JSONResponse({"ok": True})

app.mount("/webapp", StaticFiles(directory="webapp", html=True), name="webapp")

async def run_telegram_bot():
    """Run Telegram polling as an optional service; never take down the API."""
    try:
        # Import lazily so missing configuration or bot dependencies cannot
        # prevent the FastAPI application from starting.
        from bot.bot import start_bot
        await start_bot()
        logger.warning("Telegram bot stopped; API server will continue running.")
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Telegram bot failed to start or stopped unexpectedly; continuing without the bot.")

async def start_services():
    import uvicorn
    cfg = uvicorn.Config(app, host=os.getenv("SERVER_HOST", "0.0.0.0"), port=int(os.getenv("PORT", 8000)), log_level="info")
    server = uvicorn.Server(cfg)
    logger.info("Starting FastAPI server; Telegram bot is optional.")
    await asyncio.gather(server.serve(), run_telegram_bot())

if __name__ == "__main__":
    asyncio.run(start_services())
