"""Read what the CurseForge app tracks, so omaforge can take over updating those addons.

The CurseForge app keeps the addons it installed in AddonGameInstance.json:
~/.config/CurseForge/agent/GameInstances/ for the native app, or the same
path under the user's AppData/Roaming inside a Wine prefix.

The file is only ever opened for reading: never written, locked or moved.
Its format isn't documented, so this reads only what it needs, matches keys
without regard to case, and ignores everything else. An instance is any
object with an install path; its addons are the objects in its installed-addons
list. Anything not shaped like that is reported, not guessed at.
"""

import glob
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from omaforge.core import discovery, scan
from omaforge.core.providers.curseforge import RELEASE_TYPES, clean_version
from omaforge.core.providers.fingerprint import folder_fingerprint

FILE_NAME = "AddonGameInstance.json"
RELATIVE = Path("CurseForge/agent/GameInstances") / FILE_NAME
APPDATA = ("AppData/Roaming", "Application Data")

# What importing would do with one tracked addon.
WILL_TRACK, TRACKED, NOT_ON_DISK, CONFLICT = "will track", "already tracked", "not on disk", "conflict"


class CfImportError(Exception):
    pass


@dataclass
class TrackedAddon:
    addon_id: str
    name: str
    version: str
    filename: str = ""
    file_id: str = ""
    channel: str = "stable"
    folders: list[str] = field(default_factory=list)
    fingerprints: dict[str, int] = field(default_factory=dict)  # folder -> CurseForge module fingerprint


@dataclass
class Instance:
    install_path: str
    name: str = ""
    addons: list[TrackedAddon] = field(default_factory=list)


# Finding the file ----------------------------------------------------------
def _prefix_of(path: Path) -> Path | None:
    parts = path.parts
    return Path(*parts[: parts.index("drive_c")]) if "drive_c" in parts else None


def candidates(home: Path, roots: list[Path] = ()) -> list[Path]:
    """Every place the file may be: the native app, then each Wine prefix omaforge knows of."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    config = Path(xdg) if xdg and os.path.isabs(xdg) else home / ".config"
    out = [config / RELATIVE]
    prefixes = (discovery.lutris_prefixes(home) + discovery.steam_prefixes(home) + discovery.bottles_prefixes(home)
                + discovery.other_prefixes(home))
    prefixes += [p for p in (_prefix_of(Path(r)) for r in roots) if p]
    seen = set()
    for prefix in prefixes:
        real = os.path.realpath(prefix)
        if real in seen:
            continue
        seen.add(real)
        for user in sorted(glob.glob(str(Path(prefix) / "drive_c/users/*"))):
            for appdata in APPDATA:
                out.append(Path(user) / appdata / RELATIVE)
    return out


def find(home: Path, roots: list[Path] = ()) -> list[Path]:
    return [p for p in candidates(home, roots) if p.is_file()]


# Reading it -----------------------------------------------------------------
def _get(d: dict, *names: str):
    lower = {k.lower(): v for k, v in d.items() if isinstance(k, str)}
    for n in names:
        if n.lower() in lower and lower[n.lower()] not in (None, ""):
            return lower[n.lower()]
    return None


def _addon(raw: dict) -> TrackedAddon | None:
    addon_id = _get(raw, "addonID", "addonId", "projectID", "projectId", "modId")
    file = _get(raw, "installedFile", "file") or {}
    if not isinstance(file, dict):
        file = {}
    if addon_id is None:
        addon_id = _get(file, "projectId", "modId")
    if isinstance(addon_id, bool) or not isinstance(addon_id, (int, str)) or not str(addon_id).strip().isdigit():
        return None
    folders, fps = [], {}
    modules = _get(file, "modules") or _get(raw, "modules") or []
    for mod in modules if isinstance(modules, list) else []:
        if not isinstance(mod, dict):
            continue
        name = _get(mod, "foldername", "folderName", "name")
        if not isinstance(name, str) or not name or "/" in name or "\\" in name or name in (".", ".."):
            continue
        folders.append(name)
        fp = _get(mod, "fingerprint")
        if isinstance(fp, int) and not isinstance(fp, bool):
            fps[name] = fp
    display = _get(file, "displayName") or ""
    filename = _get(file, "fileName", "filename") or ""
    version = clean_version(str(display or filename)) if (display or filename) else ""
    release = _get(file, "releaseType")
    name = _get(raw, "name")
    return TrackedAddon(
        addon_id=str(addon_id).strip(),
        name=str(name) if isinstance(name, str) else "",
        version=version,
        filename=str(filename),
        file_id=str(_get(file, "id") or ""),
        channel=RELEASE_TYPES.get(release, "stable") if isinstance(release, int) else "stable",
        folders=folders,
        fingerprints=fps,
    )


def _is_instance(d) -> bool:
    return isinstance(d, dict) and isinstance(_get(d, "installPath", "installLocation"), str)


def _instances(data) -> list[dict]:
    if _is_instance(data):
        return [data]
    if isinstance(data, list):
        return [d for d in data if _is_instance(d)]
    if isinstance(data, dict):
        out = []
        for v in data.values():
            if _is_instance(v):
                out.append(v)
            elif isinstance(v, list):
                out += [d for d in v if _is_instance(d)]
        return out
    return []


def parse(data) -> list[Instance]:
    raw = _instances(data)
    if not raw:
        raise CfImportError("unrecognised format: no game instance with an install path in it")
    out = []
    for inst in raw:
        addons = _get(inst, "installedAddons", "addons") or []
        parsed = [a for a in (_addon(x) for x in addons if isinstance(x, dict))] if isinstance(addons, list) else []
        name = _get(inst, "name")
        out.append(Instance(install_path=_get(inst, "installPath", "installLocation"),
                            name=name if isinstance(name, str) else "", addons=[a for a in parsed if a]))
    return out


def load(path: Path) -> list[Instance]:
    """Read and parse the file. Opened read-only, once, and closed at once."""
    try:
        with open(path, "rb") as fh:
            body = fh.read()
    except FileNotFoundError:
        raise CfImportError(f"{path}: not found") from None
    except OSError as e:
        raise CfImportError(f"{path}: can't read it ({e.strerror or e})") from None
    try:
        data = json.loads(body.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise CfImportError(f"{path}: not UTF-8 text") from None
    except json.JSONDecodeError as e:
        raise CfImportError(f"{path}: damaged, not valid JSON ({e})") from None
    try:
        return parse(data)
    except CfImportError as e:
        raise CfImportError(f"{path}: {e}") from None


# Which omaforge client an install path is ----------------------------------
def _split(install_path: str) -> tuple[str, list[str]]:
    """(drive letter or "", path parts) of a Windows or POSIX path, without a trailing Interface/AddOns."""
    p = install_path.strip()
    if re.match(r"^[A-Za-z]:[\\/]", p) or "\\" in p:
        w = PureWindowsPath(p)
        drive = w.drive.rstrip(":").lower() if re.match(r"^[A-Za-z]:$", w.drive) else ""
        parts = [x for x in w.parts if x not in (w.anchor, "\\", "/")]
    else:
        drive, parts = "", [x for x in PurePosixPath(p).parts if x != "/"]
    if [x.lower() for x in parts[-2:]] == ["interface", "addons"]:
        parts = parts[:-2]
    return drive, parts


def _same(a: Path, b: Path) -> bool:
    return os.path.realpath(a).lower() == os.path.realpath(b).lower()


def map_client(install_path: str, clients: list, source: Path | None = None):
    """The client an instance's install path names, or None."""
    drive, parts = _split(install_path)
    if not parts:
        return None
    if drive:
        prefix = _prefix_of(source) if source else None
        exact = None
        if prefix is not None:
            exact = Path("/", *parts) if drive == "z" else prefix / f"drive_{drive}" / Path(*parts)
    else:
        exact = Path("/", *parts)
    if exact is not None:
        hits = [c for c in clients if _same(c.path, exact)]
        if len(hits) == 1:
            return hits[0]
    # The same install seen from another prefix or drive: match "World of Warcraft/_retail_".
    tail = [x.lower() for x in parts[-2:]]
    hits = [c for c in clients if [x.lower() for x in c.path.parts[-len(tail):]] == tail]
    return hits[0] if len(hits) == 1 else None


# Planning -------------------------------------------------------------------
def _row(addon: TrackedAddon, key: str, status: str, folders: list[str], version: str, reason: str = "",
         missing: list[str] | None = None) -> dict:
    return {"addon_id": addon.addon_id, "key": key, "name": addon.name or (folders[0] if folders else key),
            "version": version, "folders": folders, "missing": missing or [], "status": status, "reason": reason,
            "filename": addon.filename, "channel": addon.channel}


def plan_client(client, addons: list[TrackedAddon], records: dict[str, dict], suffixes: tuple[str, ...]) -> list[dict]:
    """One row per tracked addon: what importing would do in this client."""
    disk = scan.read_folders(client.addons_dir, suffixes)
    lower = {n.lower(): n for n in disk}
    owner = {f: k for k, r in records.items() for f in r.get("folders", [])}
    claimed: dict[str, str] = {}
    rows = []
    for a in addons:
        key = f"curseforge:{a.addon_id}"
        present = [lower[f.lower()] for f in a.folders if f.lower() in lower]
        missing = [f for f in a.folders if f.lower() not in lower]
        if not present:
            # No module list, or folders renamed: the TOC header still names the project.
            present = sorted((n for n, f in disk.items() if f.provider_ids.get("curseforge") == a.addon_id), key=str.lower)
        if key in records:
            rows.append(_row(a, key, TRACKED, records[key].get("folders", present), records[key].get("version", a.version)))
            continue
        if not present:
            rows.append(_row(a, key, NOT_ON_DISK, [], a.version, "none of its folders are in Interface/AddOns",
                             missing))
            continue
        other_ids = {f: disk[f].provider_ids["curseforge"] for f in present
                     if disk[f].provider_ids.get("curseforge") not in (None, a.addon_id)}
        owners = {f: owner[f] for f in present if f in owner}
        taken = {f: claimed[f] for f in present if f in claimed}
        if other_ids:
            f, pid = sorted(other_ids.items())[0]
            rows.append(_row(a, key, CONFLICT, present, a.version, f"{f}'s TOC names CurseForge project {pid}", missing))
            continue
        if owners:
            f, k = sorted(owners.items())[0]
            rows.append(_row(a, key, CONFLICT, present, a.version, f"{f} is already tracked as {k}", missing))
            continue
        if taken:
            f, k = sorted(taken.items())[0]
            rows.append(_row(a, key, CONFLICT, present, a.version, f"{f} is also listed for {k}", missing))
            continue
        version, reason = a.version, ""
        if a.fingerprints and all(f in a.fingerprints for f in present):
            local = {}
            for f in present:
                try:
                    local[f] = folder_fingerprint(client.addons_dir / f)
                except OSError:
                    local[f] = None
            if any(local[f] != a.fingerprints[f] for f in present):
                main = scan.main_folder(present, disk)
                version = disk[main].version or a.version
                reason = "files differ from the CurseForge app's record; version taken from the TOC"
        if not version:
            version = disk[scan.main_folder(present, disk)].version
        for f in present:
            claimed[f] = key
        rows.append(_row(a, key, WILL_TRACK, present, version, reason, missing))
    return rows
