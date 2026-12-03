"""Build the public AltStore-compatible repository index atomically."""
import json
import logging
import os
import threading
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger("bw_ipa_repo.index")
BASE = Path("repo")
PACKAGES = BASE / "packages"
_INDEX_LOCK = threading.Lock()


def rebuild_index():
    """Rebuild repo/index.json from installed IPA files and their metadata."""
    with _INDEX_LOCK:
        base_url = os.getenv("SERVER_URL", "").rstrip("/")
        result = {
            "name": "ProjectBW Repository",
            "identifier": "projectbw.ksign-repo",
            "subtitle": "A source for Ksign app",
            "description": "repo projectbw",
            "iconURL": "https://raw.githubusercontent.com/bwproject/projectbw-wiki/refs/heads/master/docs/.vuepress/public/images/logo.png",
            "website": "https://projectbw.ru/ios",
            "tintColor": "3c94fc",
            "apps": [],
        }

        PACKAGES.mkdir(parents=True, exist_ok=True)
        for ipa in sorted(PACKAGES.glob("*.ipa")):
            metadata_file = ipa.with_suffix(".json")
            if not metadata_file.is_file():
                log.warning("Skipping IPA without metadata: %s", ipa.name)
                continue
            try:
                metadata = json.loads(metadata_file.read_text("utf-8"))
                if not isinstance(metadata, dict):
                    raise ValueError("metadata root must be an object")
                versions = metadata.get("versions")
                if not isinstance(versions, list) or not versions:
                    versions = [{}]
                if not isinstance(versions[0], dict):
                    versions[0] = {}
                versions[0].update({
                    "downloadURL": f"{base_url}/repo/packages/{quote(ipa.name)}",
                    "size": ipa.stat().st_size,
                })
                metadata["versions"] = versions
                result["apps"].append(metadata)
            except Exception:
                log.exception("Skipping invalid metadata file: %s", metadata_file)

        result["apps"].sort(key=lambda item: str(item.get("name", "")).casefold())
        BASE.mkdir(parents=True, exist_ok=True)
        target = BASE / "index.json"
        temporary = BASE / "index.json.tmp"
        temporary.write_text(json.dumps(result, indent=4, ensure_ascii=False), "utf-8")
        os.replace(temporary, target)
        log.info("Repository index rebuilt: %d apps", len(result["apps"]))
        return {"count": len(result["apps"]), "path": str(target)}
