"""Safe IPA metadata extraction helpers."""
import logging
import plistlib
import shutil
import zipfile
from pathlib import Path, PurePosixPath

logger = logging.getLogger("bot.utils")
IMAGES = Path("repo/images")
IMAGES.mkdir(parents=True, exist_ok=True)


def _app_info_plist(names):
    """Prefer the main Payload/*.app Info.plist, never an extension/framework plist."""
    candidates = []
    for name in names:
        if not name.startswith("Payload/") or not name.endswith("/Info.plist"):
            continue
        parts = PurePosixPath(name).parts
        if len(parts) == 4 and parts[0] == "Payload" and parts[1].endswith(".app") and parts[2] == "Info.plist":
            # Some archives use Payload/App.app/Info.plist (three parts).
            candidates.append((0, name))
        elif len(parts) == 3 and parts[0] == "Payload" and parts[1].endswith(".app"):
            candidates.append((0, name))
        elif ".app/" in name and not any(x in name for x in ("/PlugIns/", "/Watch/", "/Frameworks/")):
            candidates.append((1, name))
    return sorted(candidates)[0][1] if candidates else None


def extract_ipa_metadata(ipa_path: Path, strict: bool = False) -> dict:
    """Extract the main app's metadata and a usable PNG icon from an IPA archive."""
    ipa_path = Path(ipa_path)
    meta = {
        "name": ipa_path.stem, "bundleIdentifier": "", "version": "1.0",
        "min_ios": "16.0", "iconURL": "", "localizedDescription": "",
        "subtitle": "", "tintColor": "3c94fc", "category": "utilities",
    }
    try:
        with zipfile.ZipFile(ipa_path, "r") as zf:
            names = zf.namelist()
            info_path = _app_info_plist(names)
            if not info_path:
                raise ValueError("main app Payload/*.app/Info.plist not found")
            with zf.open(info_path) as stream:
                plist = plistlib.load(stream)
            bundle_id = str(plist.get("CFBundleIdentifier") or "").strip()
            if not bundle_id:
                raise ValueError("CFBundleIdentifier missing from main app Info.plist")
            meta.update({
                "name": plist.get("CFBundleDisplayName") or plist.get("CFBundleName") or ipa_path.stem,
                "bundleIdentifier": bundle_id,
                "version": str(plist.get("CFBundleShortVersionString") or "1.0"),
                "min_ios": str(plist.get("MinimumOSVersion") or "16.0"),
                "localizedDescription": str(plist.get("CFBundleGetInfoString") or ""),
            })

            # Prefer a PNG in the main app's Resources; avoid extension icons.
            app_prefix = info_path.rsplit("/", 1)[0] + "/"
            icon_candidates = [
                n for n in names
                if n.startswith(app_prefix) and n.lower().endswith(".png")
                and ("appicon" in n.lower() or "icon" in Path(n).name.lower())
            ]
            if not icon_candidates:
                icon_candidates = [
                    n for n in names if n.startswith(app_prefix) and n.lower().endswith(".png")
                ]
            if icon_candidates:
                icon_path = sorted(icon_candidates, key=lambda n: ("60x60" not in n, len(n)))[0]
                target_dir = IMAGES
                target_dir.mkdir(parents=True, exist_ok=True)
                target_icon = target_dir / (ipa_path.stem + ".png")
                with zf.open(icon_path) as source, target_icon.open("wb") as dest:
                    shutil.copyfileobj(source, dest)
                meta["iconURL"] = "/repo/images/" + target_icon.name
    except Exception:
        if strict:
            raise
        logger.exception("Failed to extract metadata from %s", ipa_path)
    return meta


def get_file_size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0
