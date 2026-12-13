"""Build the public AltStore-compatible repository index atomically."""
import json
import logging
import os
import threading
import tempfile
from pathlib import Path
from urllib.parse import quote

from bot.utils import extract_ipa_metadata

log = logging.getLogger("bw_ipa_repo.index")
BASE = Path("repo")
PACKAGES = BASE / "packages"
_INDEX_LOCK = threading.Lock()


def _create_missing_metadata(ipa: Path, base_url: str) -> bool:
    """Create metadata only when absent; never replace curator-supplied JSON."""
    metadata_file = ipa.with_suffix(".json")
    if metadata_file.exists():
        return False
    try:
        extracted = extract_ipa_metadata(ipa, strict=True)
        metadata = {
            "name": extracted.get("name") or ipa.stem,
            "bundleIdentifier": extracted["bundleIdentifier"],
            "developerName": "Unknown",
            "iconURL": extracted.get("iconURL", ""),
            "localizedDescription": extracted.get("localizedDescription", ""),
            "subtitle": extracted.get("subtitle", ""),
            "tintColor": "3c94fc",
            "category": "utilities",
            "versions": [{
                "downloadURL": f"{base_url}/repo/packages/{quote(ipa.name)}",
                "size": ipa.stat().st_size,
                "version": extracted.get("version", "1.0"),
                "buildVersion": "1",
                "date": "",
                "localizedDescription": "",
                "minOSVersion": extracted.get("min_ios", "16.0"),
            }],
        }
        # A unique temp file plus an atomic hard link prevents clobbering
        # metadata created concurrently by an administrator.
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=PACKAGES,
                prefix=f".{metadata_file.name}.", suffix=".tmp", delete=False
            ) as stream:
                temporary_path = Path(stream.name)
                json.dump(metadata, stream, indent=4, ensure_ascii=False)
            try:
                os.link(temporary_path, metadata_file)
            except FileExistsError:
                pass
        finally:
            if temporary_path:
                temporary_path.unlink(missing_ok=True)
        log.info("Generated missing IPA metadata: %s", metadata_file.name)
        return metadata_file.is_file()
    except Exception:
        log.exception("Could not generate metadata for IPA: %s", ipa.name)
        return False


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
                _create_missing_metadata(ipa, base_url)
            if not metadata_file.is_file():
                log.warning("Skipping IPA; metadata extraction failed: %s", ipa.name)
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
