"""Command-line interface: scripted updates, timers and everything the UI does."""

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from omaforge import __version__
from omaforge.config import ConfigError
from omaforge.core.backup import BackupError
from omaforge.core.http import HttpError
from omaforge.core.install import InstallError
from omaforge.core.manager import Manager, ManagerError
from omaforge.core.models import CHANNELS
from omaforge.core.providers import ProviderError

PROVIDER_ALIASES = {"wowi": "wowinterface", "gh": "github", "cf": "curseforge"}


def _out(args, data, text: str) -> None:
    if args.json:
        print(json.dumps(data, indent=2, default=str))
    elif text:
        print(text)


def _table(rows: list[list[str]], header: list[str]) -> str:
    rows = [header] + rows
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(header))]
    lines = ["  ".join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def _find_addon(m: Manager, client, ref: str):
    addons = m.installed(client)
    ref_l = ref.lower()
    for test in (lambda a: a.key.lower() == ref_l,
                 lambda a: a.main_folder.lower() == ref_l,
                 lambda a: a.name.lower() == ref_l,
                 lambda a: ref_l in (f.lower() for f in a.folders)):
        hits = [a for a in addons if test(a)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ManagerError(f"{ref!r} is ambiguous: {', '.join(a.key for a in hits)}")
    raise ManagerError(f"no installed addon {ref!r} in {client.label}")


def _parse_source(ref: str) -> tuple[str, str]:
    if ref.startswith(("https://github.com/", "github.com/")):
        return "github", ref.split("github.com/", 1)[1].strip("/")
    if ":" not in ref:
        raise ManagerError("give the addon as provider:id, e.g. wowinterface:5086 or github:BigWigsMods/BigWigs")
    provider, addon_id = ref.split(":", 1)
    return PROVIDER_ALIASES.get(provider, provider), addon_id


def _notify(summary: str, body: str) -> None:
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "omaforge", "-i", "omaforge", summary, body], check=False)


def cmd_clients(m: Manager, args) -> int:
    clients = m.clients()
    rows = [[c.key, c.label, c.version_text, str(c.interface or "?"), c.product, str(c.path)] for c in clients]
    text = _table(rows, ["KEY", "CLIENT", "VERSION", "INTERFACE", "PRODUCT", "PATH"]) if rows else "no clients found"
    notes = [f"  {c.key}: {n}" for c in clients for n in c.notes]
    if notes and not args.json:
        text += "\n\nnotes:\n" + "\n".join(notes)
    _out(args, [c.to_dict() for c in clients], text)
    return 0


def _status(a) -> str:
    if a.ignored:
        return "ignored"
    if a.update_available:
        return f"-> {a.latest.version}" + (" (pinned)" if a.pinned else "")
    if a.update_error:
        return "?"
    if a.latest:
        return "up to date"
    return ""


def cmd_list(m: Manager, args) -> int:
    client = m.client(args.client)
    addons = m.installed(client)
    if args.check:
        m.check_updates(client, addons)
    rows = []
    for a in addons:
        source = f"{a.provider}:{a.source_id}" if a.provider else "unknown"
        flags = "".join(["P" if a.pinned else "", "I" if a.ignored else "", "!" if not a.compatible else "",
                         "x" if not a.loadable else ""])
        rows.append([a.name, a.version or "?", _status(a), source, a.match or "", a.channel, flags,
                     str(len(a.folders))])
    text = f"{client.label} ({client.version_text}) - {len(addons)} addons\n\n"
    text += _table(rows, ["NAME", "VERSION", "STATUS", "SOURCE", "MATCH", "CHANNEL", "FLAGS", "DIRS"]) if rows else "(none)"
    if rows:
        text += "\n\nFLAGS: P pinned, I ignored, ! may be out of date, x not loadable by this client"
    errors = [f"  {a.name}: {a.update_error}" for a in addons if _status(a) == "?"]
    if errors:
        text += "\n\n? could not be checked:\n" + "\n".join(errors)
    _out(args, {"client": client.to_dict(), "addons": [a.to_dict() for a in addons]}, text)
    return 0


def cmd_update(m: Manager, args) -> int:
    if args.all and not args.addons and not args.client:
        # Scripted `update --all`: every client that has addons.
        clients = [c for c in m.clients() if c.game is not None]
    else:
        clients = [m.client(args.client)]
    if not args.addons and not args.all:
        # `omaforge update` with nothing named behaves like `check`.
        return cmd_list(m, argparse.Namespace(**{**vars(args), "check": True}))

    rc, report, summary = 0, [], []
    for client in clients:
        keys = [_find_addon(m, client, ref).key for ref in args.addons] if args.addons else None
        backup = False if args.no_backup else None
        progress = None if args.json else (
            lambda a, c=client: print(f"{c.label}: updating {a.name} {a.version} -> {a.latest.version}", flush=True))
        res = m.update(client, keys, backup=backup, progress=progress)
        updated = [r for r in res.results if r.new]
        failed = [r for r in res.results if not r.ok]
        report.append({"client": client.key, **res.to_dict()})
        lines = []
        if res.backup:
            lines.append(f"backed up WTF to {res.backup['path']}")
        for r in res.results:
            if r.new:
                lines.append(f"updated  {r.name}: {r.old} -> {r.new}")
            elif r.error:
                lines.append(f"failed   {r.name}: {r.error}")
            elif args.addons:
                lines.append(f"skipped  {r.name}: {r.skipped}")
        if not updated and not failed:
            lines.append("everything is up to date")
        if not args.json:
            print(f"{client.label}:\n  " + "\n  ".join(lines) if len(clients) > 1 else "\n".join(lines))
        if failed:
            rc = 1
        if updated or failed:
            part = f"{client.label}: {len(updated)} updated"
            if failed:
                part += f", failed: {', '.join(r.name for r in failed)}"
            summary.append(part)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    if args.notify and summary:
        _notify("omaforge addon updates", "\n".join(summary))
    return rc


def _count(n: int) -> str:
    if not n:
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.0f}k"
    return str(n)


def _age(ts: int) -> str:
    if not ts:
        return ""
    days = int((time.time() - ts) // 86400)
    return "today" if days < 1 else f"{days}d ago" if days < 60 else f"{days // 30}mo ago" if days < 730 else f"{days // 365}y ago"


SEARCH_SORTS = {
    "relevance": None,
    "downloads": lambda r: -r.downloads,
    "popular": lambda r: (r.rank or 10**9, -r.downloads_monthly),
    "favorites": lambda r: -r.favorites,
    "updated": lambda r: -r.updated,
    "name": lambda r: r.name.lower(),
}


def _addon_rows(results, numbered=False, offset=0):
    rows = []
    for i, r in enumerate(results, offset + 1):
        row = [f"{r.provider}:{r.id}", r.name, _count(r.downloads), _count(r.downloads_monthly),
               _count(r.favorites), _age(r.updated), r.author]
        rows.append([str(i)] + row if numbered else row)
    header = ["SOURCE", "NAME", "DOWNLOADS", "MONTH", "FAVS/STARS", "UPDATED", "AUTHOR"]
    return rows, (["#"] + header if numbered else header)


def cmd_search(m: Manager, args) -> int:
    client = m.client(args.client)
    providers = [PROVIDER_ALIASES.get(p, p) for p in args.provider] if args.provider else None
    unknown = [p for p in providers or [] if p not in m.providers]
    if unknown:
        raise ManagerError(f"unknown or disabled provider {unknown[0]!r}")
    query = " ".join(args.query)
    if not query.strip() and not (args.author or "").strip():
        raise ManagerError("give a search query, --author NAME, or both")
    results, errors = m.search(client, query, providers, author=args.author)
    if SEARCH_SORTS[args.sort]:
        results.sort(key=SEARCH_SORTS[args.sort])
    rows, header = _addon_rows(results[: args.limit])
    text = _table(rows, header) if rows else "no results"
    if not rows and "github" in m.providers and "github" in (providers or m.providers):
        if args.author or "author:" in query.lower():
            text += "\nGitHub author search only finds that account's repositories tagged wow-addon"
        else:
            text += ("\nGitHub search only finds repositories tagged wow-addon; "
                     "for any other, give owner/repo (e.g. omaforge install github:funkydude/BugSack)")
    for p, e in errors.items():
        text += f"\n{p}: {e}"
    _out(args, {"results": [r.to_dict() for r in results], "errors": errors}, text)
    return 0


def cmd_explore(m: Manager, args) -> int:
    client = m.client(args.client)
    if args.categories:
        cats = m.categories(client, PROVIDER_ALIASES.get(args.provider, args.provider))
        _out(args, cats, "\n".join(f"{c['id']:>6}  {c['name']}" for c in cats) or "no categories")
        return 0
    results = m.explore(client, PROVIDER_ALIASES.get(args.provider, args.provider), args.sort, args.category,
                        args.offset, args.limit)
    rows, header = _addon_rows(results, numbered=True, offset=args.offset)
    _out(args, [r.to_dict() for r in results],
         f"Top {client.label} addons on {args.provider} by {args.sort}\n\n" + (_table(rows, header) if rows else "none"))
    return 0


def cmd_install(m: Manager, args) -> int:
    client = m.client(args.client)
    rc = 0
    for ref in args.addons:
        provider, addon_id = _parse_source(ref)
        try:
            rec = m.install(client, provider, addon_id, args.channel, args.force)
            warn = " (flavor not verified for this client)" if rec["compat"] != "ok" else ""
            warn += f" from {rec['via']}" if rec.get("via") else ""
            _out(args, rec, f"installed {rec['name']} {rec['version']} into {client.label}: {', '.join(rec['folders'])}{warn}")
        except (ManagerError, ProviderError, HttpError, InstallError) as e:
            print(f"{ref}: {e}", file=sys.stderr)
            rc = 1
    return rc


def _confirm(question: str) -> bool:
    if not sys.stdin.isatty():
        print(f"{question} Not a terminal, so pass --yes to confirm.", file=sys.stderr)
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def cmd_uninstall(m: Manager, args) -> int:
    client = m.client(args.client)
    rc = 0
    for ref in args.addons:
        a = _find_addon(m, client, ref)
        if not a.provider and not args.yes and not _confirm(
                f"{a.name} is unknown to omaforge; remove {', '.join(a.folders)}?"):
            print(f"skipped {a.name}", file=sys.stderr)
            rc = 1
            continue
        removed = m.uninstall(client, a.key)
        _out(args, {"key": a.key, "removed": removed}, f"removed {a.name}: {', '.join(removed)}")
    return rc


def cmd_pref(m: Manager, args) -> int:
    client = m.client(args.client)
    a = _find_addon(m, client, args.addon)
    values = {
        "pin": {"pinned": True}, "unpin": {"pinned": False},
        "ignore": {"ignored": True}, "unignore": {"ignored": False},
    }.get(args.cmd) or {"channel": args.channel}
    m.set_pref(client, a.key, **values)
    _out(args, {"key": a.key, **values}, f"{a.name}: " + ", ".join(f"{k}={v}" for k, v in values.items()))
    return 0


def cmd_backup(m: Manager, args) -> int:
    client = m.client(args.client)
    if args.action == "create":
        b = m.backup(client)
        _out(args, b.to_dict() if b else None, f"backed up to {b.path}" if b else "no WTF folder to back up")
    elif args.action == "list":
        bs = m.backups(client)
        rows = [[b.id, time.strftime("%Y-%m-%d %H:%M", time.localtime(b.created)), b.reason, f"{b.size / 1e6:.1f} MB"] for b in bs]
        _out(args, [b.to_dict() for b in bs], _table(rows, ["ID", "CREATED", "REASON", "SIZE"]) if rows else "no backups")
    else:
        if not args.id:
            raise ManagerError("backup restore needs a backup id (see `omaforge backup list`)")
        safety = m.restore(client, args.id)
        _out(args, {"restored": args.id, "safety": safety.to_dict() if safety else None},
             f"restored {args.id}" + (f"; previous WTF saved as {safety.id}" if safety else ""))
    return 0


def cmd_export(m: Manager, args) -> int:
    client = m.client(args.client)
    data = m.export(client)
    text = json.dumps(data, indent=2) + "\n"
    if args.file and args.file != "-":
        Path(args.file).write_text(text)
        print(f"exported {len(data['addons'])} addons to {args.file}"
              + (f" ({len(data['unknown'])} unknown addons listed but not re-installable)" if data["unknown"] else ""))
    else:
        sys.stdout.write(text)
    return 0


def cmd_import(m: Manager, args) -> int:
    try:
        data = json.loads(sys.stdin.read() if args.file == "-" else Path(args.file).read_text())
    except OSError as e:
        raise ManagerError(f"cannot read {args.file}: {e.strerror}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ManagerError(f"{args.file} is not valid JSON: {e}") from None
    client = m.client(args.client)
    progress = None if args.json else (lambda e: print(f"installing {e.get('name', e['id'])}", flush=True))
    results = m.import_list(client, data, progress)
    lines = [f"{'ok      ' if r.ok else 'failed  '}{r.name}: {r.new or r.skipped or r.error}" for r in results]
    _out(args, [r.to_dict() for r in results], "\n".join(lines) or "nothing to import")
    return 0 if all(r.ok for r in results) else 1


def _date(ts) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else ""


ZIP_STATUS = {"new": "new", "update": "update", "older": "older", "installed": "installed",
              "different": "differs"}


def cmd_downloads(m: Manager, args) -> int:
    client = m.client(args.client)
    data = m.downloads(client)
    lines = [f"Addon zips in {data['folder']} (compared with {client.label})"]
    if not data["exists"]:
        lines.append("that folder doesn't exist; set another with downloads.folder in config.toml")
    rows = [[z["file"], z["title"], z["version"] or "?", z["installed_version"] or "-", ZIP_STATUS[z["status"]],
             ", ".join(c["label"] for c in z["clients"]) or "none"] for z in data["zips"]]
    lines.append("")
    lines.append(_table(rows, ["FILE", "ADDON", "ZIP", "INSTALLED", "STATUS", "FITS"]) if rows else "no addon zips")
    if data["skipped"]:
        lines.append("")
        lines.append("skipped:")
        lines += [f"  {s['file']}: {s['reason']}" for s in data["skipped"]]
    if rows:
        lines.append("")
        lines.append("install one with: omaforge install-zip <file>")
    _out(args, {"client": client.key, **data}, "\n".join(lines))
    return 0


def cmd_install_zip(m: Manager, args) -> int:
    client = m.client(args.client)
    path = Path(args.file).expanduser()
    if not path.is_absolute() and not path.exists():
        candidate = m.downloads_dir() / args.file  # a bare name from `omaforge downloads`
        if candidate.exists():
            path = candidate
    rec = m.install_zip(client, path, force=args.force)
    note = f" (was {rec['replaced']})" if rec["replaced"] else ""
    if not rec["recorded"]:
        note += "; no source in its TOC, so updates aren't checked"
    if rec["compat"] != "ok":
        note += f"; built for another game version than {client.label}"
    _out(args, rec, f"installed {rec['name']} {rec['version'] or '?'} into {client.label} from {path.name}: "
         f"{', '.join(rec['folders'])}{note}")
    return 0


def cmd_import_curseforge(m: Manager, args) -> int:
    client = m.client(args.client) if args.client else None
    res = m.import_curseforge(client, args.file, apply=not args.dry_run)
    lines = [f"from {res['source']}"]
    for g in res["clients"]:
        rows = [[r["name"], r["version"] or "?", ", ".join(r["folders"]) or "-",
                 r["status"] + (f" ({r['reason']})" if r["reason"] else "")] for r in g["rows"]]
        lines += ["", f"{g['label']} ({g['path']})", _table(rows, ["ADDON", "VERSION", "FOLDERS", "STATUS"])
                  if rows else "(no addons)"]
    for u in res["unmapped"]:
        lines += ["", f"not matched to a client: {u['install_path']} ({u['addons']} addons)"]
    will = res["counts"].get("will track", 0)
    lines.append("")
    if args.dry_run:
        lines.append(f"dry run: {will} addon{'s' if will != 1 else ''} would be tracked; nothing was changed")
    else:
        lines.append(f"now tracking {res['applied']} addon{'s' if res['applied'] != 1 else ''} as curseforge:<id>"
                     if res["applied"] else "nothing new to track")
    _out(args, res, "\n".join(lines))
    return 0


def cmd_versions(m: Manager, args) -> int:
    client = m.client(args.client)
    a = _find_addon(m, client, args.addon)
    data = m.versions(client, a.key)
    if not data["history"]:
        _out(args, data, f"{data['name']}: {data['note']}")
        return 0
    rows = []
    for v in data["versions"]:
        notes = [n for n, on in (("installed", v["installed"]), ("latest", v["latest"])) if on]
        if v["blocked"]:
            notes.append(f"blocked: {v['reason']}")
        rows.append([v["id"], v["version"], _date(v["date"]), v["channel"], ", ".join(notes)])
    head = f"{data['name']} ({data['key']}), installed {data['installed'] or '?'}" + (" (pinned)" if data["pinned"] else "")
    _out(args, data, head + "\n\n" + (_table(rows, ["ID", "VERSION", "DATE", "CHANNEL", "NOTE"]) if rows
                                       else f"no releases for {client.label}"))
    return 0


def cmd_install_version(m: Manager, args) -> int:
    client = m.client(args.client)
    a = _find_addon(m, client, args.addon)
    res = m.install_version(client, a.key, args.release, pin=not args.no_pin,
                            backup=False if args.no_backup else None)
    rec = res["record"]
    text = f"installed {rec['name']} {rec['version']} (was {res['previous'] or '?'})"
    if res["backup"]:
        text += f"\nbacked up WTF to {res['backup']['path']}"
    if res["pinned"]:
        text += "\npinned it, so Update all keeps this version; `omaforge unpin` to allow updates again"
    elif not res["latest"] and not res["was_pinned"]:
        text += "\nnot pinned: Update all will replace it with the latest"
    _out(args, res, text)
    return 0


def cmd_roots(m: Manager, args) -> int:
    if args.action == "add":
        root = m.roots_add(args.path)
        print(f"added {root}")
    elif args.action == "remove":
        m.roots_remove(args.path)
        print(f"removed {args.path}")
    roots = sorted({str(c.root) for c in m.clients(refresh=True)})
    _out(args, {"roots": roots, "manual": m.cfg["roots"]["paths"]},
         "\n".join(roots) if args.action == "list" else "")
    return 0


def cmd_providers(m: Manager, args) -> int:
    rows = [[p.name, p.label, "yes" if p.available else "no",
             p.unavailable_reason or ("built-in key" if p.config.get("builtin") else "")] for p in m.providers.values()]
    _out(args, [{"name": r[0], "available": r[2] == "yes", "reason": r[3]} for r in rows],
         _table(rows, ["NAME", "PROVIDER", "AVAILABLE", "NOTE"]))
    return 0


def cmd_setup(m, args) -> int:
    from omaforge import integration

    home = Path.home()
    try:
        if args.remove:
            menu = integration.remove_menu(home)
            bind = integration.remove_binding(home)
            print("removed omaforge from the Omarchy menu" if menu else "no menu entry to remove")
            print("removed the omaforge keybinding" if bind else "no keybinding to remove")
            return 0
        integration.require_omarchy()
        path = integration.install_menu(home)
        print(f"added \"WoW Addons\" to the Omarchy menu ({path})")
        if args.keybind:
            path = integration.install_binding(home, args.keybind)
            print(f"bound {integration.normalize_keys(args.keybind)} to omaforge ({path})")
    except integration.SetupError as e:
        print(f"omaforge: {e}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="omaforge", description="World of Warcraft addon manager for Omarchy. "
                                "Run without arguments to open the app.")
    p.add_argument("--version", action="version", version=f"omaforge {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--client", help="client key, folder (retail, classic_beta) or game (forever)")
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--offline", action="store_true", help="use cached provider data only")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("clients", parents=[common], help="list detected WoW clients").set_defaults(fn=cmd_clients)
    s = sub.add_parser("list", parents=[common], help="list installed addons")
    s.add_argument("--check", action="store_true", help="also check for updates")
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser("check", parents=[common], help="check for updates")
    s.set_defaults(fn=cmd_list, check=True)
    s = sub.add_parser("update", parents=[common], help="update addons")
    s.add_argument("addons", nargs="*", help="addons to update (key, folder or name)")
    s.add_argument("--all", action="store_true", help="update everything not pinned or ignored")
    s.add_argument("--no-backup", action="store_true", help="skip the WTF backup before a bulk update")
    s.add_argument("--notify", action="store_true", help="send a desktop notification with the result")
    s.set_defaults(fn=cmd_update)
    s = sub.add_parser(
        "search", parents=[common], help="search enabled providers",
        description="Search enabled providers. Exact name matches come first.\n\n"
                    "To list one author's addons use --author NAME or put author:NAME in the\n"
                    "query (author:\"two words\" for names with spaces); other words narrow\n"
                    "that list. A query that is exactly an author's name also lists that\n"
                    "author's addons.",
        epilog="examples: omaforge search -c forever --author ninepointlabs\n"
               "          omaforge search -c forever author:ninepointlabs rogue\n"
               "          omaforge search -c forever \"forever rogue\"",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    s.add_argument("query", nargs="*", help="words to search for; may include author:NAME")
    s.add_argument("-a", "--author", help="list this author's addons (CurseForge or WoWInterface author, GitHub user or org)")
    s.add_argument("-p", "--provider", action="append", help="limit to a provider (repeatable)")
    s.add_argument("-n", "--limit", type=int, default=25)
    s.add_argument("-s", "--sort", choices=tuple(SEARCH_SORTS), default="relevance")
    s.set_defaults(fn=cmd_search)
    s = sub.add_parser("explore", parents=[common], help="top addons for a game")
    s.add_argument("-p", "--provider", default="curseforge", help="curseforge (default) or wowinterface")
    s.add_argument("-s", "--sort", choices=("popular", "downloads", "updated", "favorites", "name"), default="popular")
    s.add_argument("--category", help="category id (see --categories)")
    s.add_argument("--categories", action="store_true", help="list the provider's categories")
    s.add_argument("-n", "--limit", type=int, default=25)
    s.add_argument("--offset", type=int, default=0)
    s.set_defaults(fn=cmd_explore)
    s = sub.add_parser("install", parents=[common], help="install addons (provider:id)")
    s.add_argument("addons", nargs="+")
    s.add_argument("--channel", choices=CHANNELS)
    s.add_argument("--force", action="store_true", help="take over folders owned by another addon")
    s.set_defaults(fn=cmd_install)
    s = sub.add_parser("uninstall", parents=[common], help="remove addons and all their folders")
    s.add_argument("addons", nargs="+")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask before removing unknown addons")
    s.set_defaults(fn=cmd_uninstall)
    for name, desc in (("pin", "keep an addon at its version"), ("unpin", "allow updates again"),
                       ("ignore", "hide an addon from update checks"), ("unignore", "check it again")):
        s = sub.add_parser(name, parents=[common], help=desc)
        s.add_argument("addon")
        s.set_defaults(fn=cmd_pref)
    s = sub.add_parser("channel", parents=[common], help="set an addon's release channel")
    s.add_argument("addon")
    s.add_argument("channel", choices=CHANNELS)
    s.set_defaults(fn=cmd_pref)
    s = sub.add_parser("backup", parents=[common], help="back up or restore the WTF folder")
    s.add_argument("action", nargs="?", choices=("create", "list", "restore"), default="create")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cmd_backup)
    s = sub.add_parser("export", parents=[common], help="export the addon list as JSON")
    s.add_argument("file", nargs="?", default="-")
    s.set_defaults(fn=cmd_export)
    s = sub.add_parser("import", parents=[common], help="install addons from an exported list")
    s.add_argument("file")
    s.set_defaults(fn=cmd_import)
    s = sub.add_parser("downloads", parents=[common], help="list addon zips in the downloads folder")
    s.set_defaults(fn=cmd_downloads)
    s = sub.add_parser("install-zip", parents=[common], help="install an addon zip you downloaded")
    s.add_argument("file", help="path to the zip, or a file name in the downloads folder")
    s.add_argument("--force", action="store_true",
                   help="install even if built for another game version, and take over folders owned by another addon")
    s.set_defaults(fn=cmd_install_zip)
    s = sub.add_parser("import-curseforge", parents=[common],
                       help="track the addons the CurseForge app installed (reads its list; downloads nothing)")
    s.add_argument("--dry-run", action="store_true", help="show what would be tracked; change nothing")
    s.add_argument("--file", help="the app's AddonGameInstance.json, if it isn't found")
    s.set_defaults(fn=cmd_import_curseforge)
    s = sub.add_parser("versions", parents=[common], help="list an addon's releases")
    s.add_argument("addon")
    s.set_defaults(fn=cmd_versions)
    s = sub.add_parser("install-version", parents=[common], help="install a given release of an addon (and pin it)")
    s.add_argument("addon")
    s.add_argument("release", help="release id or version, from `omaforge versions`")
    s.add_argument("--no-pin", action="store_true", help="don't pin an older release")
    s.add_argument("--no-backup", action="store_true", help="skip the WTF backup")
    s.set_defaults(fn=cmd_install_version)
    s = sub.add_parser("roots", parents=[common], help="list, add or remove install roots")
    s.add_argument("action", nargs="?", choices=("list", "add", "remove"), default="list")
    s.add_argument("path", nargs="?")
    s.set_defaults(fn=cmd_roots)
    sub.add_parser("providers", parents=[common], help="show provider status").set_defaults(fn=cmd_providers)
    s = sub.add_parser("setup", help="integrate with Omarchy (menu entry, optional keybinding)")
    s.add_argument("target", choices=("omarchy",))
    s.add_argument("--keybind", metavar="KEYS", help="also bind a key, e.g. 'SUPER + SHIFT + Z'")
    s.add_argument("--remove", action="store_true", help="undo the integration")
    s.set_defaults(fn=cmd_setup, json=False, offline=False, client=None)
    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "roots" and args.action in ("add", "remove") and not args.path:
        print("roots add/remove needs a path", file=sys.stderr)
        return 2
    if args.cmd == "setup":
        return cmd_setup(None, args)
    try:
        m = Manager()
        if m.state.recovered:
            print(f"omaforge: warning: {m.state.recovery_message()}", file=sys.stderr)
        if args.offline:
            m.http.offline = True
        return args.fn(m, args)
    except (ManagerError, ProviderError, HttpError, InstallError, BackupError, ConfigError) as e:
        print(f"omaforge: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
