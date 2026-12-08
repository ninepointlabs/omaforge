"""Addon zips in the downloads folder: what they hold, and how they compare to what is installed.

Everything here only reads. A zip is opened, its member list checked with the
same rules the installer uses, and its `.toc` files read straight from the
archive; nothing is extracted except into a scratch folder in the cache when
two copies have to be compared by fingerprint. The user's zip is never
moved, renamed or deleted.
"""

import os
import re
import shutil
import uuid
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from omaforge import paths
from omaforge.core import install, scan
from omaforge.core import toc as tocmod
from omaforge.core.models import Folder
from omaforge.core.providers.fingerprint import folder_fingerprint

# Zips larger than this (expanded) are not extracted just to compare fingerprints.
FINGERPRINT_LIMIT = 256 << 20

# What a zip is to the selected client.
NEW, UPDATE, OLDER, INSTALLED, DIFFERENT = "new", "update", "older", "installed", "different"


class ZipError(Exception):
    pass


def downloads_dir(cfg: dict | None = None, home: Path | None = None) -> Path:
    """The folder to look in: the setting, else the XDG download dir, else ~/Downloads."""
    home = home or Path.home()
    configured = ((cfg or {}).get("downloads") or {}).get("folder") or ""
    if configured.strip():
        return Path(os.path.expanduser(configured.strip()))
    env = os.environ.get("XDG_DOWNLOAD_DIR", "")
    if env and os.path.isabs(os.path.expandvars(env)):
        return Path(os.path.expandvars(env))
    xdg_config = os.environ.get("XDG_CONFIG_HOME") or str(home / ".config")
    try:
        text = (Path(xdg_config) / "user-dirs.dirs").read_text("utf-8", errors="replace")
    except OSError:
        text = ""
    m = re.search(r'^\s*XDG_DOWNLOAD_DIR\s*=\s*"([^"]*)"', text, re.M)
    if m:
        value = m.group(1).replace("$HOME", str(home))
        if os.path.isabs(value) and value.rstrip("/") != str(home):
            return Path(value)
    return home / "Downloads"


def _version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def compare_versions(a: str, b: str) -> int | None:
    """-1, 0 or 1 as `a` is older, the same as or newer than `b`; None when they can't be compared."""
    from omaforge.core.manager import same_version

    if a and b and same_version(a, b):
        return 0
    ka, kb = _version_key(a), _version_key(b)
    if not ka or not kb:
        return None
    return (ka > kb) - (ka < kb)


@dataclass
class ZipAddon:
    """One addon zip, as read from the archive."""

    path: Path
    size: int
    mtime: float
    folders: list[str]
    main_folder: str
    title: str
    version: str
    interfaces: list[int]
    provider_ids: dict[str, str]
    # folder -> {toc suffix (None for the plain .toc): parsed TOC}
    tocs: dict[str, dict[str | None, tocmod.Toc]] = field(default_factory=dict)
    expanded: int = 0  # bytes once extracted

    @property
    def file(self) -> str:
        return self.path.name

    def toc_for(self, folder: str, suffixes: tuple[str, ...] | list[str]) -> tocmod.Toc | None:
        """The TOC a client with these suffixes would load, as toc.select_toc picks it."""
        cands = self.tocs.get(folder, {})
        for s in suffixes:
            if s.lower() in cands:
                return cands[s.lower()]
        return cands.get(None)

    def to_dict(self) -> dict:
        return {
            "path": str(self.path),
            "file": self.file,
            "size": self.size,
            "mtime": self.mtime,
            "folders": list(self.folders),
            "main_folder": self.main_folder,
            "title": self.title,
            "version": self.version,
            "interfaces": list(self.interfaces),
            "provider_ids": dict(self.provider_ids),
        }


def _toc_name(folder: str) -> re.Pattern:
    return re.compile(rf"^{re.escape(folder)}(?:[-_]([A-Za-z0-9]+))?\.toc$", re.I)


def _addon_folders(names: list[str]) -> tuple[str, list[str]]:
    """(prefix inside the zip, addon folder names) the same way install.extract finds them."""

    def at(prefix: str) -> list[str]:
        found = set()
        for n in names:
            if not n.startswith(prefix):
                continue
            parts = PurePosixPath(n[len(prefix):]).parts
            if len(parts) == 2 and _toc_name(parts[0]).match(parts[1]):
                found.add(parts[0])
        return sorted(found, key=str.lower)

    folders = at("")
    if folders:
        return "", folders
    tops = {PurePosixPath(n).parts[0] for n in names if PurePosixPath(n).parts}
    dirs = {t for t in tops if any(n.startswith(t + "/") for n in names) and not t.startswith("__MACOSX")}
    if len(dirs) == 1:
        prefix = next(iter(dirs)) + "/"
        return prefix, at(prefix)
    return "", []


def inspect(path: Path, max_uncompressed: int = install.MAX_UNCOMPRESSED) -> ZipAddon:
    """Read an addon zip without extracting it. ZipError says why it can't be used."""
    try:
        st = path.stat()
        with zipfile.ZipFile(path) as zf:
            try:
                members = install._safe_members(zf, max_uncompressed)
            except install.InstallError as e:
                raise ZipError(str(e)) from None
            names = [i.filename.replace("\\", "/") for i in members]
            by_name = {i.filename.replace("\\", "/"): i for i in members}
            prefix, folders = _addon_folders(names)
            if not folders:
                raise ZipError("no addon folders (no .toc files)")
            tocs: dict[str, dict[str | None, tocmod.Toc]] = {}
            for folder in folders:
                pattern = _toc_name(folder)
                for n in names:
                    parts = PurePosixPath(n[len(prefix):]).parts if n.startswith(prefix) else ()
                    if len(parts) == 2 and parts[0] == folder and (m := pattern.match(parts[1])):
                        text = zf.read(by_name[n]).decode("utf-8", errors="replace")
                        suffix = m.group(1).lower() if m.group(1) else None
                        tocs.setdefault(folder, {})[suffix] = tocmod.parse(text, folder, parts[1])
            expanded = sum(i.file_size for i in members)
    except ZipError:
        raise
    except FileNotFoundError:
        raise ZipError("the file is gone") from None
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, ValueError) as e:
        raise ZipError(f"not a valid zip ({e})") from None
    except OSError as e:
        raise ZipError(f"can't read it ({e.strerror or e})") from None

    meta = {}
    for name in folders:
        cands = tocs[name]
        t = cands.get(None) or cands[sorted(cands, key=lambda s: s or "")[0]]
        meta[name] = Folder(name=name, title=t.title, version=t.version, interfaces=t.interfaces,
                            dependencies=t.dependencies, provider_ids=t.provider_ids, website=t.website,
                            author=tocmod.clean_text(t.get("author")), load_on_demand=t.load_on_demand,
                            loadable=True)
    main = scan.main_folder(folders, meta)
    ids: dict[str, str] = {}
    for name in [main] + folders:
        for p, pid in meta[name].provider_ids.items():
            ids.setdefault(p, pid)
    interfaces = sorted({i for t in tocs[main].values() for i in t.interfaces}, reverse=True)
    version = meta[main].version or next((meta[f].version for f in folders if meta[f].version), "")
    return ZipAddon(path=path, size=st.st_size, mtime=st.st_mtime, folders=folders, main_folder=main,
                    title=meta[main].title, version=version, interfaces=interfaces, provider_ids=ids, tocs=tocs,
                    expanded=expanded)


def list_zips(folder: Path, max_uncompressed: int = install.MAX_UNCOMPRESSED) -> tuple[list[ZipAddon], list[dict]]:
    """(addon zips, newest first; [{"file", "reason"}] for zips that aren't usable addon zips)."""
    found, skipped = [], []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return [], []
    for entry in entries:
        if entry.suffix.lower() != ".zip" or entry.name.startswith("."):
            continue
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        try:
            found.append(inspect(entry, max_uncompressed))
        except ZipError as e:
            skipped.append({"file": entry.name, "path": str(entry), "reason": str(e)})
    found.sort(key=lambda z: (-z.mtime, z.file.lower()))
    skipped.sort(key=lambda s: s["file"].lower())
    return found, skipped


# (path, size, mtime) -> fingerprints, so relisting the folder doesn't unpack unchanged zips again.
_fingerprint_cache: dict[tuple[str, int, float], dict[str, int] | None] = {}


def fingerprints(z: ZipAddon, max_uncompressed: int = install.MAX_UNCOMPRESSED) -> dict[str, int] | None:
    """CurseForge folder fingerprints of the zip's folders, or None if it is too big or can't be read.

    Extracts into a scratch folder in the cache (removed afterwards); the zip itself is only read.
    """
    if z.expanded > min(FINGERPRINT_LIMIT, max_uncompressed):
        return None
    key = (str(z.path), z.size, z.mtime)
    if key in _fingerprint_cache:
        return _fingerprint_cache[key]
    scratch = paths.cache_dir() / "zipcheck" / uuid.uuid4().hex
    try:
        install.extract(z.path, scratch, max_uncompressed)
        out = {f: folder_fingerprint(scratch / f) for f in z.folders if (scratch / f).is_dir()}
    except (install.InstallError, OSError):
        out = None
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if len(_fingerprint_cache) > 256:
        _fingerprint_cache.clear()
    _fingerprint_cache[key] = out
    return out


def disk_fingerprints(addons_dir: Path, names: list[str]) -> dict[str, int]:
    out = {}
    for n in names:
        try:
            out[n] = folder_fingerprint(addons_dir / n)
        except OSError:
            continue
    return out
