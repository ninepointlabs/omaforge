"""The one entry point the CLI and the UI use. Everything else is plumbing."""

import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from omaforge import __version__, config as configmod, paths
from omaforge.core import backup as backupmod
from omaforge.core import cf_app_import as cfimport
from omaforge.core import discovery, flavors, install, scan
from omaforge.core import downloads as dlmod
from omaforge.core import search as searchmod
from omaforge.core.discovery import Client
from omaforge.core.flavors import parse_version
from omaforge.core.http import Http, HttpError
from omaforge.core.models import (CHANNELS, AddonDetails, InstalledAddon, Release, RemoteAddon, star_keys, star_record,
                                  channel_allows, starred_addon)
from omaforge.core.providers import GameContext, Provider, ProviderError, build as build_providers
from omaforge.core.providers.base import DistributionDisabled
from omaforge.core.state import State

EXPORT_FORMAT = "omaforge.addons"


class ManagerError(Exception):
    pass


def same_version(a: str, b: str) -> bool:
    def norm(v: str) -> str:
        v = re.sub(r"\.(zip|rar|7z)$", "", (v or "").strip().lower())
        return v[1:] if v.startswith("v") and v[1:2].isdigit() else v

    return norm(a) == norm(b)


def display_name(toc_title: str, repo: str) -> str:
    """A GitHub addon's name: its TOC title, unless that is decorated ("<DBM Core> Main Core")."""
    if toc_title and not re.search(r"[<>\[\]{}]", toc_title):
        return toc_title
    words = re.sub(r"([a-z])([A-Z])", r"\1 \2", repo.split("/")[-1]).replace("-", " ").replace("_", " ")
    return words.strip() or repo


@dataclass
class UpdateResult:
    key: str
    name: str
    old: str
    new: str = ""
    ok: bool = True
    skipped: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class BulkResult:
    results: list[UpdateResult] = field(default_factory=list)
    backup: dict | None = None

    def to_dict(self) -> dict:
        return {"results": [r.to_dict() for r in self.results], "backup": self.backup}


class Manager:
    def __init__(self, cfg: dict | None = None, state: State | None = None, http: Http | None = None,
                 table: flavors.FlavorTable | None = None, home: Path | None = None):
        self.cfg = cfg if cfg is not None else configmod.load()
        self.state = state or State()
        self.http = http or Http(offline=self.cfg["network"]["offline"])
        self.table = table or flavors.load()
        self.home = home
        self.providers: dict[str, Provider] = build_providers(self.http, self.cfg)
        self._clients: list[Client] | None = None

    # Clients --------------------------------------------------------------
    def clients(self, refresh: bool = False) -> list[Client]:
        if self._clients is None or refresh:
            roots = self.cfg["roots"]
            self._clients = discovery.discover(self.table, roots["paths"], roots["autodetect"], self.home)
        return self._clients

    def client(self, selector: str | None = None) -> Client:
        clients = self.clients()
        if not clients:
            raise ManagerError("no World of Warcraft clients found; add an install with `omaforge roots add <path>`")
        if not selector:
            if len(clients) == 1:
                return clients[0]
            live_retail = [c for c in clients if c.game and c.game.id == "retail" and c.channel == "live"]
            return (live_retail or clients)[0]
        s = selector.lower().strip("_")
        exact = [c for c in clients if s in (c.key.lower(), c.folder.strip("_").lower(), c.label.lower())]
        if len(exact) == 1:
            return exact[0]
        by_game = [c for c in clients if c.game and c.game.id == s]
        if len(by_game) == 1:
            return by_game[0]
        matches = exact or by_game
        if matches:
            raise ManagerError(f"{selector!r} matches several clients: {', '.join(c.key for c in matches)}")
        raise ManagerError(f"no client {selector!r}; known: {', '.join(c.key for c in clients)}")

    def ctx(self, client: Client) -> GameContext:
        if client.game is None:
            raise ManagerError(f"{client.folder}: unknown game for product {client.product!r}; add a rule to flavors.toml")
        return GameContext(client.game, parse_version(client.version), client.interface, client.addons_dir)

    def roots_add(self, path: str) -> Path:
        root = discovery.normalize_root(Path(path))
        if root is None:
            raise ManagerError(f"{path}: no World of Warcraft install found there")
        cfg = configmod.load()
        if str(root) not in cfg["roots"]["paths"]:
            cfg["roots"]["paths"].append(str(root))
            configmod.save(cfg)
        self.cfg["roots"]["paths"] = cfg["roots"]["paths"]
        self._clients = None
        return root

    def roots_remove(self, path: str) -> None:
        cfg = configmod.load()
        root = discovery.normalize_root(Path(path))
        kept = [p for p in cfg["roots"]["paths"] if p not in (path, str(root) if root else None)]
        if kept == cfg["roots"]["paths"]:
            raise ManagerError(f"{path} isn't in your roots (see `omaforge roots`)")
        cfg["roots"]["paths"] = kept
        configmod.save(cfg)
        self.cfg["roots"]["paths"] = cfg["roots"]["paths"]
        self._clients = None

    # Installed addons -----------------------------------------------------
    def _suffixes(self, client: Client) -> tuple[str, ...]:
        return client.game.toc_suffixes if client.game else ()

    def _compatible(self, client: Client, interfaces: list[int]) -> bool:
        ci = client.interface
        if not ci or not interfaces:
            return True
        return any(i // 10000 == ci // 10000 and i // 100 >= ci // 100 for i in interfaces)

    def installed(self, client: Client) -> list[InstalledAddon]:
        self.state.reload()
        folders = scan.read_folders(client.addons_dir, self._suffixes(client))
        records = self.state.addons(client.key)
        owned = {k: [f for f in r.get("folders", []) if f in folders] for k, r in records.items()}
        groups = scan.group_folders(folders, owned)

        by_folder_owner = {f: k for k, fs in owned.items() for f in fs}
        managed_groups, free_groups = [], []
        for g in groups:
            (managed_groups if g[0] in by_folder_owner else free_groups).append(g)

        claims = self._claim(client, free_groups, folders, set(by_folder_owner))
        addons: list[InstalledAddon] = []
        for g in managed_groups:
            k = by_folder_owner[g[0]]
            rec = records[k]
            addons.append(self._addon(client, g, folders, key=k, provider=rec["provider"], source_id=rec["id"],
                                      match="state", name=rec.get("name"), version=rec.get("version"), managed=True))
        for g, match in claims:
            if match is None:
                main = scan.main_folder(g, folders)
                addons.append(self._addon(client, g, folders, key=f"local:{main}"))
            else:
                addons.append(self._addon(client, g, folders, key=f"{match.provider}:{match.addon_id}",
                                          provider=match.provider, source_id=match.addon_id, match=match.how,
                                          version=match.version or None))
        addons.sort(key=lambda a: a.name.lower())
        return addons

    def _claim(self, client, groups, folders, taken: set[str]):
        """Let providers claim unowned groups, merging groups a claim spans."""
        if client.game is None:
            return [(g, None) for g in groups]
        ctx = self.ctx(client)
        remaining = [list(g) for g in groups]
        result = []
        for provider in self.providers.values():
            if not remaining:
                break
            try:
                matches = provider.match_installed(remaining, folders, ctx)
            except (ProviderError, HttpError):
                continue
            claimed_folders: set[str] = set()
            for m in matches:
                span = [g for g in remaining if set(g) & set(m.folders) and not set(g) & claimed_folders]
                if not span:
                    continue
                merged = sorted({f for g in span for f in g} | (set(m.folders) - taken - claimed_folders), key=str.lower)
                merged = [f for f in merged if f in folders]
                claimed_folders |= set(merged)
                result.append((merged, m))
            remaining = [g for g in remaining if not set(g) & claimed_folders]
        result += [(g, None) for g in remaining]
        # Two groups can claim the same addon (e.g. split by the heuristics): merge them.
        merged: dict[str, tuple[list[str], object]] = {}
        out = []
        for g, m in result:
            if m is None:
                out.append((g, None))
                continue
            k = f"{m.provider}:{m.addon_id}"
            if k in merged:
                merged[k][0].extend(g)
            else:
                merged[k] = (list(g), m)
        out += [(sorted(set(g), key=str.lower), m) for g, m in merged.values()]
        return out

    def _addon(self, client, group, folders, key, provider=None, source_id=None, match=None, name=None,
               version=None, managed=False) -> InstalledAddon:
        main = scan.main_folder(group, folders)
        f = folders[main]
        links = {}
        for fname in group:
            for p, pid in folders[fname].provider_ids.items():
                links.setdefault(p, pid)
        prefs = self.state.prefs(client.key, key)
        return InstalledAddon(
            key=key,
            name=name or f.title,
            main_folder=main,
            folders=group,
            version=version if version is not None else f.version,
            author=f.author,
            provider=provider,
            source_id=source_id,
            match=match,
            links=links,
            managed=managed,
            compatible=self._compatible(client, f.interfaces),
            loadable=f.loadable,
            channel=prefs["channel"],
            pinned=prefs["pinned"],
            ignored=prefs["ignored"],
        )

    # Updates --------------------------------------------------------------
    def _latest(self, client: Client, addon: InstalledAddon) -> InstalledAddon:
        provider = self.providers.get(addon.provider or "")
        if provider is None:
            addon.update_error = "no provider" if addon.provider is None else f"{addon.provider} disabled"
            return addon
        if not provider.available:
            addon.update_error = f"{provider.label}: {provider.unavailable_reason}"
            return addon
        try:
            addon.latest = provider.resolve(addon.source_id, self.ctx(client), addon.channel)
            if addon.latest is None:
                addon.update_error = f"no {addon.channel} release for {client.label}"
            elif same_version(addon.latest.version, addon.version):
                addon.latest.version = addon.version
        except (ProviderError, HttpError) as e:
            addon.update_error = str(e)
        return addon

    def check_updates(self, client: Client, addons: list[InstalledAddon] | None = None) -> list[InstalledAddon]:
        addons = addons if addons is not None else self.installed(client)
        todo = [a for a in addons if a.provider and not a.ignored]
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda a: self._latest(client, a), todo))
        return addons

    def update(self, client: Client, keys: list[str] | None = None, backup: bool | None = None,
               progress=None) -> BulkResult:
        """Update the given addons, or every updatable one when `keys` is None."""
        addons = self.check_updates(client)
        by_key = {a.key: a for a in addons}
        if keys is not None:
            missing = [k for k in keys if k not in by_key]
            if missing:
                raise ManagerError(f"not installed: {', '.join(missing)}")
            targets = [by_key[k] for k in keys]
        else:
            targets = [a for a in addons if a.update_available and not a.pinned and not a.ignored]

        result = BulkResult()
        pending = [a for a in targets if a.update_available and not a.pinned]
        bulk = keys is None or len(keys) > 1
        if backup is None:
            backup = bulk and self.cfg["backups"]["before_bulk_update"]
        if pending and backup:
            b = backupmod.create(client.wtf_dir, client.key, "before-update", self.cfg["backups"]["keep"])
            result.backup = b.to_dict() if b else None

        for a in targets:
            r = UpdateResult(a.key, a.name, a.version)
            if a.pinned:
                r.skipped = "pinned"
            elif a.update_error and not a.latest:
                r.ok, r.error = False, a.update_error
            elif not a.update_available:
                r.skipped = "up to date"
            else:
                if progress:
                    progress(a)
                try:
                    self._install_release(client, a.latest, previous=a.folders, name=a.name,
                                          replace_key=a.key)
                    r.new = a.latest.version
                except Exception as e:  # keep going; report per addon
                    r.ok, r.error = False, str(e)
            result.results.append(r)
        return result

    # Install / uninstall --------------------------------------------------
    def search(self, client: Client, query: str, providers: list[str] | None = None,
               author: str | None = None) -> tuple[list[RemoteAddon], dict[str, str]]:
        """Search the enabled providers.

        `author` (or an `author:name` prefix in the query) lists that author's addons,
        narrowed by any other words in the query. A plain query that is exactly an
        author's name also brings in that author's addons. Exact name matches come first.
        """
        ctx = self.ctx(client)
        text, prefixed = searchmod.parse_query(query)
        author = (author or "").strip() or prefixed
        results, errors = [], {}
        for name, p in self.providers.items():
            if providers and name not in providers:
                continue
            if not p.available:
                continue
            try:
                if author:
                    found = p.by_author(author, ctx)
                    results += [r for r in found if searchmod.matches_text(r, text)] if text else found
                    continue
                results += p.search(text, ctx)
            except (ProviderError, HttpError) as e:
                errors[name] = str(e)
                continue
            try:
                results += p.by_author(text, ctx)
            except (ProviderError, HttpError):
                pass  # the plain search worked; a failed author lookup is not worth an error
        return searchmod.rank(searchmod.dedupe(results), text, author or text), errors

    def explore_sources(self) -> list[dict]:
        return [{"name": p.name, "label": p.label, "sorts": list(p.explore_sorts)}
                for p in self.providers.values() if p.explore_sorts and p.available]

    def explore(self, client: Client, provider: str, sort: str = "popular", category: str | None = None,
                offset: int = 0, limit: int = 50) -> list[RemoteAddon]:
        p = self.providers.get(provider)
        if p is None:
            raise ManagerError(f"unknown or disabled provider {provider!r}")
        if not p.explore_sorts:
            raise ManagerError(f"{p.label} has no ranked addon lists")
        p.require()
        return p.top(self.ctx(client), sort, category or None, offset, limit)

    def categories(self, client: Client, provider: str) -> list[dict]:
        p = self.providers.get(provider)
        if p is None:
            raise ManagerError(f"unknown or disabled provider {provider!r}")
        if not p.available:
            return []
        return p.categories(self.ctx(client))

    def details(self, client: Client, provider: str, addon_id: str) -> AddonDetails:
        p = self.providers.get(provider)
        if p is None:
            raise ManagerError(f"unknown or disabled provider {provider!r}")
        p.require()
        return p.details(addon_id, self.ctx(client))

    def install(self, client: Client, provider: str, addon_id: str, channel: str | None = None,
                force: bool = False) -> dict:
        p = self.providers.get(provider)
        if p is None:
            raise ManagerError(f"unknown or disabled provider {provider!r}")
        p.require()
        key = f"{provider}:{addon_id}"
        channel = channel or self.state.prefs(client.key, key)["channel"]
        if channel not in CHANNELS:
            raise ManagerError(f"channel must be one of {', '.join(CHANNELS)}")
        try:
            release = p.resolve(addon_id, self.ctx(client), channel)
        except HttpError as e:
            if e.status == 404:
                raise ManagerError(f"no {p.label} addon {addon_id!r}") from e
            raise
        except DistributionDisabled as e:
            alt = self._alternate_source(client, provider, addon_id, channel)
            if alt is None:
                raise ManagerError(f"{e}, and no GitHub or WoWInterface copy was found; get it from curseforge.com") from e
            rec = self.install(client, *alt, channel=channel, force=force)
            rec["via"] = f"{alt[0]} (CurseForge downloads disabled by the author)"
            return rec
        if release is None:
            raise ManagerError(f"no {channel} release for {client.label}")
        # Adopt an existing unmanaged copy so its folders are replaced, not duplicated.
        previous, name = [], None
        for a in self.installed(client):
            if a.key == key:
                previous, name = a.folders, a.name
        if name is None:
            try:
                name = p.get_addon(addon_id, self.ctx(client)).name
            except (ProviderError, HttpError):
                name = addon_id
        rec = self._install_release(client, release, previous=previous, name=name, replace_key=key, force=force)
        with self.state.transaction() as st:
            st.set_pref(client.key, key, channel=channel)
        return rec

    def _alternate_source(self, client: Client, provider: str, addon_id: str, channel: str) -> tuple[str, str] | None:
        """Where else to get an addon whose CurseForge author blocks third-party downloads."""
        p = self.providers.get(provider)
        if not hasattr(p, "alternates"):
            return None
        ctx = self.ctx(client)
        try:
            repo, folders = p.alternates(addon_id, ctx)
        except (ProviderError, HttpError):
            return None
        gh = self.providers.get("github")
        if repo and gh and gh.available:
            try:
                if gh.resolve(repo, ctx, channel):
                    return "github", repo
            except (ProviderError, HttpError):
                pass
        wowi = self.providers.get("wowinterface")
        if folders and wowi and wowi.available:
            try:
                wid = wowi.find_by_folders(folders, ctx)
                if wid and wowi.resolve(wid, ctx, channel):
                    return "wowinterface", wid
            except (ProviderError, HttpError):
                pass
        return None

    def _install_release(self, client: Client, release: Release, previous: list[str], name: str,
                         replace_key: str, force: bool = False) -> dict:
        install.cleanup_scratch(client.addons_dir)
        dl_dir = paths.cache_dir() / "downloads"
        zip_path = dl_dir / f"{uuid.uuid4().hex}.zip"
        provider = self.providers[release.provider]
        try:
            max_download, _ = configmod.download_limits(self.cfg)
            self.http.download(release.download_url, zip_path, provider.download_headers(release), max_download)
            rec = {
                "provider": release.provider,
                "id": release.addon_id,
                "name": name,
                "version": release.version,
                "filename": release.filename,
                "release_date": release.date,
                "release_channel": release.channel,
                "compat": release.compat,
            }
            return self._install_archive(client, zip_path, f"{release.provider}:{release.addon_id}", rec,
                                         previous=previous, replace_key=replace_key, force=force)
        finally:
            zip_path.unlink(missing_ok=True)

    def _install_archive(self, client: Client, zip_path: Path, key: str | None, rec: dict, previous: list[str],
                         replace_key: str, force: bool = False) -> dict:
        """Swap an archive's folders into AddOns and record them under `key` (no record when None).

        The archive is only read: a downloaded one is removed by the caller, a user's zip is left alone.
        """
        install.cleanup_scratch(client.addons_dir)
        _, max_expanded = configmod.download_limits(self.cfg)
        mine = {k for k in (key, replace_key) if k}
        with self.state.transaction() as st:
            owners = {f: k for k, r in st.addons(client.key).items() if k not in mine for f in r.get("folders", [])}
            new = install.install_zip(zip_path, client.addons_dir, previous=previous, owners=owners, force=force,
                                      max_uncompressed=max_expanded)
            name = rec.get("name") or ""
            if rec.get("provider") == "github":
                # A repo name ("WeakAuras2") is a poor display name; use the addon's own title.
                folders = scan.read_folders(client.addons_dir, self._suffixes(client))
                present = [f for f in new if f in folders]
                if present:
                    name = display_name(folders[scan.main_folder(present, folders)].title, rec["id"])
            # Folders taken over from other records (with --force) leave those records.
            for k, r in list(st.addons(client.key).items()):
                if k in mine:
                    continue
                r["folders"] = [f for f in r.get("folders", []) if f not in new]
                if not r["folders"]:
                    st.remove_record(client.key, k)
            if replace_key and replace_key != key:
                st.remove_record(client.key, replace_key)
            out = {"provider": rec.get("provider"), "id": rec.get("id"), "name": name, "version": rec.get("version", ""),
                   "folders": new}
            out.update({k: v for k, v in rec.items() if k not in out})
            out.update(installed_at=int(time.time()), omaforge=__version__)
            if key:
                st.set_record(client.key, key, out)
        return out

    def uninstall(self, client: Client, key: str) -> list[str]:
        addon = next((a for a in self.installed(client) if a.key == key), None)
        if addon is None:
            raise ManagerError(f"not installed: {key}")
        removed = install.remove_folders(client.addons_dir, addon.folders)
        with self.state.transaction() as st:
            st.remove_record(client.key, key)
            st.client(client.key)["prefs"].pop(key, None)
        return removed

    # Preferences ----------------------------------------------------------
    def set_pref(self, client: Client, key: str, **values) -> None:
        if "channel" in values and values["channel"] not in CHANNELS:
            raise ManagerError(f"channel must be one of {', '.join(CHANNELS)}")
        with self.state.transaction() as st:
            st.set_pref(client.key, key, **values)

    # Downloads folder: addon zips the user downloaded by hand ---------------
    def downloads_dir(self) -> Path:
        return dlmod.downloads_dir(self.cfg, self.home)

    def _fits(self, client: Client, z: dlmod.ZipAddon) -> bool:
        """Whether the client would load the zip's main folder and its TOC is for this game version."""
        t = z.toc_for(z.main_folder, self._suffixes(client))
        return t is not None and self._compatible(client, t.interfaces)

    def _zip_match(self, client: Client, z: dlmod.ZipAddon, disk: dict, records: dict, groups: list[list[str]],
                   compare: bool = True) -> dict:
        """What a zip is to this client: the installed addon it replaces, and whether it is newer."""
        lower = {n.lower(): n for n in disk}
        present = [lower[f.lower()] for f in z.folders if f.lower() in lower]
        renamed = not present
        if renamed:
            present = [n for n, f in disk.items() if any(f.provider_ids.get(p) == i for p, i in z.provider_ids.items())]
        toc_key = next((f"{p}:{z.provider_ids[p]}" for p in ("curseforge", "wowinterface") if p in z.provider_ids), None)
        if not present:
            return {"status": dlmod.NEW, "key": toc_key, "managed": False, "installed_version": "",
                    "installed_folders": []}
        # The record owning the zip's main folder is the addon it replaces. A record owning only
        # some other folder of the zip is another addon, and installing over it is a conflict.
        main_disk = lower.get(z.main_folder.lower())
        owner = next((k for k, r in records.items() if main_disk in r.get("folders", [])), None) if main_disk else None
        if owner is None and toc_key in records:
            owner = toc_key
        if owner is None and renamed:  # folders renamed, matched by TOC id
            owner = next((k for k, r in records.items() if set(r.get("folders", [])) & set(present)), None)
        if owner:
            installed = [f for f in records[owner].get("folders", []) if f in disk]
            version = records[owner].get("version", "")
            key = owner
        else:
            installed = sorted({f for g in groups if set(g) & set(present) for f in g}, key=str.lower)
            main = scan.main_folder(installed, disk)
            version = disk[main].version
            ids = {p: i for f in installed for p, i in disk[f].provider_ids.items()}
            key = toc_key or next((f"{p}:{ids[p]}" for p in ("curseforge", "wowinterface") if p in ids), None)
        out = {"key": key, "managed": bool(owner), "installed_version": version, "installed_folders": installed}
        if not compare:
            return out
        cmp = dlmod.compare_versions(z.version, version)
        if cmp == 1:
            out["status"] = dlmod.UPDATE
        elif cmp == -1:
            out["status"] = dlmod.OLDER
        else:
            _, max_expanded = configmod.download_limits(self.cfg)
            zfp = dlmod.fingerprints(z, max_expanded) if set(z.folders) <= set(disk) else None
            same = zfp is not None and zfp == dlmod.disk_fingerprints(client.addons_dir, list(zfp))
            if same or (zfp is None and cmp == 0):
                out["status"] = dlmod.INSTALLED
            else:
                out["status"] = dlmod.DIFFERENT
        return out

    def _disk(self, client: Client) -> tuple[dict, dict, list[list[str]]]:
        self.state.reload()
        disk = scan.read_folders(client.addons_dir, self._suffixes(client))
        records = self.state.addons(client.key)
        owned = {k: [f for f in r.get("folders", []) if f in disk] for k, r in records.items()}
        return disk, records, scan.group_folders(disk, owned)

    def downloads(self, client: Client) -> dict:
        """Addon zips in the downloads folder and what each is to `client`. Reads only; no network."""
        folder = self.downloads_dir()
        _, max_expanded = configmod.download_limits(self.cfg)
        zips, skipped = dlmod.list_zips(folder, max_expanded)
        disk, records, groups = self._disk(client)
        clients = [c for c in self.clients() if c.game is not None]
        out = []
        for z in zips:
            fits = [c for c in clients if self._fits(c, z)]
            target = client if client in fits else (fits[0] if fits else client)
            out.append({**z.to_dict(), **self._zip_match(client, z, disk, records, groups),
                        "fits": client in fits,
                        "clients": [{"key": c.key, "label": c.label} for c in fits],
                        "target": {"key": target.key, "label": target.label, "fits": target in fits}})
        return {"folder": str(folder), "exists": folder.is_dir(), "zips": out, "skipped": skipped}

    def inspect_zip(self, client: Client, path: str | Path) -> dict:
        """What a zip holds and whether `client` would load it; ManagerError when it isn't an addon zip."""
        path = Path(os.path.expanduser(str(path)))
        _, max_expanded = configmod.download_limits(self.cfg)
        try:
            z = dlmod.inspect(path, max_expanded)
        except dlmod.ZipError as e:
            raise ManagerError(f"{path.name}: {e}") from None
        return {**z.to_dict(), "fits": self._fits(client, z),
                "clients": [{"key": c.key, "label": c.label} for c in self.clients() if c.game and self._fits(c, z)]}

    def install_zip(self, client: Client, path: str | Path, force: bool = False, any_client: bool = False) -> dict:
        """Install an addon zip the user has, through the same safe swap as a download. The zip is left as it is.

        `any_client` installs a zip whose TOC is for another game version; `force` also
        takes over folders another addon owns.
        """
        path = Path(os.path.expanduser(str(path)))
        if not path.is_file():
            raise ManagerError(f"{path}: no such file")
        _, max_expanded = configmod.download_limits(self.cfg)
        try:
            z = dlmod.inspect(path, max_expanded)
        except dlmod.ZipError as e:
            raise ManagerError(f"{path.name}: {e}") from None
        fits = self._fits(client, z)
        if not fits and not (any_client or force):
            t = z.toc_for(z.main_folder, self._suffixes(client))
            why = "no TOC this client loads" if t is None else \
                f"interface {', '.join(map(str, t.interfaces)) or '?'}, client is {client.interface or '?'}"
            raise ManagerError(f"{path.name} isn't built for {client.label} ({why}); "
                               "install it anyway with --force")
        disk, records, groups = self._disk(client)
        m = self._zip_match(client, z, disk, records, groups, compare=False)
        key = m["key"]
        old = records.get(key, {}) if key else {}
        provider, _, addon_id = (key or "").partition(":")
        rec = {"provider": old.get("provider", provider or None), "id": old.get("id", addon_id or None),
               "name": old.get("name") or z.title, "version": z.version, "filename": path.name,
               "release_date": int(z.mtime), "release_channel": "stable", "compat": "ok" if fits else "mismatch",
               "source": "zip"}
        # Only folders omaforge recorded are removed when the zip no longer ships them;
        # folders grouped by guesswork are just overwritten where the zip has them.
        previous = m["installed_folders"] if m["managed"] else []
        rec = self._install_archive(client, path, key, rec, previous=previous, replace_key=key or "", force=force)
        rec["recorded"] = bool(key)
        rec["replaced"] = m["installed_version"]
        return rec

    # Version history and rollback ------------------------------------------
    def _find(self, client: Client, key: str) -> InstalledAddon:
        addon = next((a for a in self.installed(client) if a.key == key), None)
        if addon is None:
            raise ManagerError(f"not installed: {key}")
        return addon

    def _history(self, client: Client, addon: InstalledAddon) -> tuple[Provider | None, list[Release], str]:
        """(provider, releases newest first, why there's no history or "")."""
        if not addon.provider:
            return None, [], f"{addon.name} has no known source, so there is no version history"
        p = self.providers.get(addon.provider)
        if p is None:
            return None, [], f"{addon.provider} is disabled in settings"
        if addon.provider == "wowinterface":
            return p, [], "WoWInterface keeps only the latest release of an addon, so there is no version history"
        p.require()
        try:
            releases = p.versions(addon.source_id, self.ctx(client))
        except HttpError as e:
            if e.status == 404:
                raise ManagerError(f"no {p.label} addon {addon.source_id!r}") from e
            raise
        return p, sorted(releases, key=lambda r: -r.date), ""

    @staticmethod
    def _release_id(r: Release) -> str:
        return r.extra.get("file_id") or r.version

    def versions(self, client: Client, key: str) -> dict:
        """An addon's releases for this client, newest first, with the installed one marked."""
        addon = self._find(client, key)
        p, releases, note = self._history(client, addon)
        rec = self.state.record(client.key, addon.key) or {}
        latest = next((r for r in releases if channel_allows(addon.channel, r.channel)), None)
        installed_at = next((r for r in releases if rec.get("filename") and r.filename == rec["filename"]), None) \
            or next((r for r in releases if same_version(r.version, addon.version)), None)
        rows = []
        for r in releases:
            blocked = r.provider == "curseforge" and not r.download_url
            rows.append({
                "id": self._release_id(r), "version": r.version, "date": r.date, "channel": r.channel,
                "filename": r.filename, "compat": r.compat, "installed": r is installed_at, "latest": r is latest,
                "blocked": blocked,
                "reason": "the author allows this file only on curseforge.com" if blocked else "",
            })
        return {"key": addon.key, "name": addon.name, "provider": addon.provider, "source_id": addon.source_id,
                "installed": addon.version, "channel": addon.channel, "pinned": addon.pinned, "ignored": addon.ignored,
                "history": not note, "note": note, "versions": rows}

    def install_version(self, client: Client, key: str, release_id: str, pin: bool = True,
                        backup: bool | None = None) -> dict:
        """Install one release of an installed addon. Pinned afterwards unless it is the latest."""
        addon = self._find(client, key)
        p, releases, note = self._history(client, addon)
        if note:
            raise ManagerError(note)
        want = release_id.strip()
        pick = next((r for r in releases if self._release_id(r) == want), None) \
            or next((r for r in releases if same_version(r.version, want)), None) \
            or next((r for r in releases if r.filename and r.filename == want), None)
        if pick is None:
            raise ManagerError(f"{addon.name} has no release {want!r} for {client.label} (see `omaforge versions`)")
        if not pick.download_url:
            if not hasattr(p, "fill_download_url"):
                raise ManagerError(f"{addon.name} {pick.version} has no download")
            try:
                p.fill_download_url(pick)
            except DistributionDisabled as e:
                raise ManagerError(f"{e}; get {pick.version} from curseforge.com") from e
        latest = next((r for r in releases if channel_allows(addon.channel, r.channel)), None)
        is_latest = pick is latest
        if backup is None:
            backup = self.cfg["backups"]["before_bulk_update"]
        b = backupmod.create(client.wtf_dir, client.key, "before-version-change", self.cfg["backups"]["keep"]) \
            if backup else None
        rec = self._install_release(client, pick, previous=addon.folders, name=addon.name, replace_key=addon.key)
        pinned = False
        if pin and not is_latest and not addon.pinned:
            self.set_pref(client, f"{pick.provider}:{pick.addon_id}", pinned=True)
            pinned = True
        return {"record": rec, "previous": addon.version, "latest": is_latest, "pinned": pinned,
                "was_pinned": addon.pinned, "backup": b.to_dict() if b else None}

    # The CurseForge app's list of installed addons -------------------------
    def curseforge_app_files(self) -> list[Path]:
        return cfimport.find(self.home or Path.home(), [c.root for c in self.clients()])

    def import_curseforge(self, client: Client | None = None, file: str | Path | None = None,
                          apply: bool = False) -> dict:
        """Preview (or, with `apply`, record) the addons the CurseForge app tracks, as curseforge:<id>.

        Nothing is downloaded or installed and pins, ignores and channels are left alone.
        The app's file is only read.
        """
        if file:
            source = Path(os.path.expanduser(str(file)))
        else:
            found = self.curseforge_app_files()
            if not found:
                looked = cfimport.candidates(self.home or Path.home(), [c.root for c in self.clients()])
                raise ManagerError("the CurseForge app's AddonGameInstance.json was not found; looked in "
                                   + ", ".join(str(p) for p in looked[:4]) + (" and Wine prefixes" if len(looked) > 4 else "")
                                   + " (give it with --file)")
            source = found[0]
        try:
            instances = cfimport.load(source)
        except cfimport.CfImportError as e:
            raise ManagerError(str(e)) from None
        clients = [c for c in self.clients() if c.game is not None]
        per_client: dict[str, list] = {}
        by_key = {c.key: c for c in clients}
        unmapped = []
        for inst in instances:
            c = cfimport.map_client(inst.install_path, clients, source)
            if c is None:
                unmapped.append({"install_path": inst.install_path, "name": inst.name, "addons": len(inst.addons),
                                 "reason": "no omaforge client at that path"})
                continue
            if client is not None and c.key != client.key:
                continue
            per_client.setdefault(c.key, []).extend(inst.addons)

        def plan(state) -> list[dict]:
            return [{"client": k, "label": by_key[k].label, "path": str(by_key[k].path),
                     "rows": cfimport.plan_client(by_key[k], addons, state.addons(k), self._suffixes(by_key[k]))}
                    for k, addons in per_client.items()]

        self.state.reload()
        groups = plan(self.state)
        applied = 0
        if apply and any(r["status"] == cfimport.WILL_TRACK for g in groups for r in g["rows"]):
            with self.state.transaction() as st:
                groups = plan(st)  # again, under the lock
                for g in groups:
                    for r in g["rows"]:
                        if r["status"] != cfimport.WILL_TRACK:
                            continue
                        st.set_record(g["client"], r["key"], {
                            "provider": "curseforge", "id": r["addon_id"], "name": r["name"], "version": r["version"],
                            "folders": r["folders"], "filename": r["filename"], "release_date": 0,
                            "release_channel": r["channel"], "compat": "ok", "installed_at": int(time.time()),
                            "omaforge": __version__, "source": "curseforge-app"})
                        r["applied"] = True
                        applied += 1
        counts: dict[str, int] = {}
        for g in groups:
            for r in g["rows"]:
                counts[r["status"]] = counts.get(r["status"], 0) + 1
        return {"source": str(source), "applied": applied, "dry_run": not apply, "clients": groups,
                "unmapped": unmapped, "counts": counts}

    # Stars ----------------------------------------------------------------
    def stars(self) -> list[dict]:
        """Starred addons as RemoteAddon dicts, the most recently starred first."""
        self.state.reload()
        found = (starred_addon(k, r) for k, r in self.state.stars().items())
        return sorted((a for a in found if a), key=lambda a: (-a["starred_at"], a["name"].lower()))

    def set_starred(self, addon: dict, value: bool) -> None:
        """Star a remote or installed addon (as a dict), or take the star off it and the sources its TOC links to."""
        keys = star_keys(addon)
        if not keys:
            raise ManagerError(f"{addon.get('name', 'this addon')}: no known source, so it can't be starred")
        with self.state.transaction() as st:
            if value:
                st.stars()[keys[0]] = star_record(addon, int(time.time()))
            else:
                for key in keys:
                    st.stars().pop(key, None)

    # Backups --------------------------------------------------------------
    def backup(self, client: Client, reason: str = "manual") -> backupmod.Backup | None:
        return backupmod.create(client.wtf_dir, client.key, reason, self.cfg["backups"]["keep"])

    def backups(self, client: Client) -> list[backupmod.Backup]:
        return backupmod.list_backups(client.key)

    def restore(self, client: Client, backup_id: str) -> backupmod.Backup | None:
        return backupmod.restore(backupmod.find(client.key, backup_id), client.wtf_dir, client.key,
                                 self.cfg["backups"]["keep"])

    # Export / import ------------------------------------------------------
    def export(self, client: Client) -> dict:
        addons = self.installed(client)
        return {
            "format": EXPORT_FORMAT,
            "version": 1,
            "exported": int(time.time()),
            "game": client.game.id if client.game else None,
            "client": client.label,
            "addons": [
                {"provider": a.provider, "id": a.source_id, "name": a.name, "version": a.version,
                 "channel": a.channel, "pinned": a.pinned, "ignored": a.ignored}
                for a in addons if a.provider
            ],
            "unknown": [{"name": a.name, "folders": a.folders} for a in addons if not a.provider],
        }

    def import_list(self, client: Client, data: dict, progress=None) -> list[UpdateResult]:
        if not isinstance(data, dict) or data.get("format") != EXPORT_FORMAT:
            raise ManagerError("not an omaforge addon list")
        installed = {a.key for a in self.installed(client)}
        out = []
        for entry in data.get("addons", []):
            key = f"{entry['provider']}:{entry['id']}"
            r = UpdateResult(key, entry.get("name", key), "")
            if key in installed:
                r.skipped = "already installed"
            else:
                if progress:
                    progress(entry)
                try:
                    rec = self.install(client, entry["provider"], entry["id"], entry.get("channel", "stable"))
                    r.new = rec["version"]
                except Exception as e:
                    r.ok, r.error = False, str(e)
            if r.ok:
                self.set_pref(client, key, pinned=bool(entry.get("pinned")), ignored=bool(entry.get("ignored")),
                              channel=entry.get("channel", "stable"))
            out.append(r)
        return out
