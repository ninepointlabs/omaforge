"""Search by author (author: prefix, --author, a bare author name) and the exact-name ranking."""

import copy
import json

import pytest
from conftest import FakeHttp
from test_providers import FILELIST, ctx

from omaforge import cli, config
from omaforge.core import search
from omaforge.core.http import HttpError
from omaforge.core.manager import Manager
from omaforge.core.models import RemoteAddon
from omaforge.core.providers.curseforge import API as CF, CurseForge
from omaforge.core.providers.github import API as GH, GitHub
from omaforge.core.providers.wowinterface import API as WOWI, WoWInterface

GH_SEARCH = f"{GH}/search/repositories?q="


def gh_repo(owner, name, stars=0, description=""):
    return {"full_name": f"{owner}/{name}", "name": name, "owner": {"login": owner}, "description": description,
            "html_url": f"https://github.com/{owner}/{name}", "stargazers_count": stars,
            "pushed_at": "2026-12-01T00:00:00Z"}


def cf_mod(mid, name, author, author_id, vt=517):
    return {"id": mid, "name": name, "authors": [{"id": author_id, "name": author}], "downloadCount": 10,
            "latestFilesIndexes": [{"gameVersionTypeId": vt, "releaseType": 1, "filename": f"{name}-1.zip"}]}


def cf_search(vt=517, **filters):
    # Same parameter order as CurseForge._search, so the URL (and cache entry) is exact.
    import urllib.parse

    return f"{CF}/mods/search?" + urllib.parse.urlencode(
        {"gameId": 1, **filters, "gameVersionTypeId": vt, "sortField": 2, "sortOrder": "desc", "pageSize": 50})


# --- query parsing and ranking ------------------------------------------------

@pytest.mark.parametrize("query, expected", [
    ("author:ninepointlabs", ("", "ninepointlabs")),
    ("AUTHOR:ninepointlabs rogue", ("rogue", "ninepointlabs")),
    ("rogue author:ninepointlabs helper", ("rogue helper", "ninepointlabs")),
    ('author:"Some Name" bars', ("bars", "Some Name")),
    ("forever rogue", ("forever rogue", None)),
    ("coauthor:x", ("coauthor:x", None)),
    ("author:", ("author:", None)),
])
def test_parse_query(query, expected):
    assert search.parse_query(query) == expected


def test_author_query_quotes_names_with_spaces():
    assert search.author_query("ninepointlabs") == "author:ninepointlabs"
    assert search.author_query("Some Name") == 'author:"Some Name"'
    assert search.parse_query(search.author_query("Some Name")) == ("", "Some Name")


def ra(provider, id, name, author="x"):
    return RemoteAddon(provider=provider, id=id, name=name, author=author)


def test_exact_name_ranks_first_whatever_the_provider():
    results = [ra("curseforge", "1", "Rogue - Lockpick Helper"), ra("curseforge", "2", "Forever Rogue BIS"),
               ra("wowinterface", "3", "Rogue Bars"), ra("github", "ninepointlabs/forever-rogue", "forever-rogue")]
    ranked = search.rank(results, "forever rogue")
    assert [r.id for r in ranked] == ["ninepointlabs/forever-rogue", "1", "2", "3"]
    # Titles match the same way: punctuation and case do not matter.
    assert search.rank(results, "rogue bars")[0].id == "3"


def test_ordinary_queries_keep_their_order():
    results = [ra("curseforge", str(i), n) for i, n in enumerate(["Bartender4", "Bar Plus", "Barber"])]
    assert search.rank(results, "bar") == results


def test_author_matches_rank_after_exact_names():
    results = [ra("curseforge", "1", "Something"), ra("github", "tyg/x", "x", "Tyg_Rys"),
               ra("curseforge", "2", "tyg rys")]
    assert [r.id for r in search.rank(results, "tyg_rys", "tyg_rys")] == ["2", "tyg/x", "1"]


def test_multi_author_curseforge_entries_match_each_author():
    a = ra("curseforge", "1", "Thing", "alice, Bob")
    assert search.by_author(a, "bob") and search.by_author(a, "Alice") and not search.by_author(a, "ali")


# --- GitHub -------------------------------------------------------------------

def test_github_by_author_uses_user_and_topic_qualifiers():
    url = f"{GH_SEARCH}user%3Aninepointlabs%20topic%3Awow-addon&sort=stars&per_page=100"
    http = FakeHttp({url: {"items": [gh_repo("ninepointlabs", "forever-rogue"), gh_repo("ninepointlabs", "parzelles-addon"),
                                     gh_repo("someoneelse", "fork")]}})
    found = GitHub(http, {}).by_author("ninepointlabs", ctx())
    assert [r.id for r in found] == ["ninepointlabs/forever-rogue", "ninepointlabs/parzelles-addon"]
    assert all(r.author == "ninepointlabs" for r in found)
    assert http.requests == [url]


def test_github_by_author_unknown_account_is_empty():
    http = FakeHttp()
    http.status = 422  # GitHub: "The listed users ... cannot be searched"
    assert GitHub(http, {}).by_author("nosuchuser", ctx()) == []


def test_github_by_author_other_errors_propagate():
    http = FakeHttp()
    http.status = 403
    with pytest.raises(HttpError):
        GitHub(http, {}).by_author("ninepointlabs", ctx())


def test_github_by_author_skips_names_that_cannot_be_logins():
    http = FakeHttp()
    for name in ("forever rogue", "owner/repo", "-bad", "a" * 40, ""):
        assert GitHub(http, {}).by_author(name, ctx()) == []
    assert http.requests == []


# --- CurseForge ---------------------------------------------------------------

def test_curseforge_by_author_finds_the_id_then_lists_by_author_id():
    http = FakeHttp({
        # searchFilter matches author names as well as titles.
        cf_search(searchFilter="tyg_rys"): {"data": [cf_mod(1, "Lockpick Atlas", "Tyg_Rys", 146),
                                                     cf_mod(9, "Tyg Helper", "someone", 7)]},
        cf_search(authorId=146): {"data": [cf_mod(1, "Lockpick Atlas", "Tyg_Rys", 146),
                                           cf_mod(2, "Poison Satchel", "Tyg_Rys", 146)]},
    })
    found = CurseForge(http, {"api_key": "k"}).by_author("tyg_rys", ctx())
    assert [(r.id, r.author) for r in found] == [("1", "Tyg_Rys"), ("2", "Tyg_Rys")]


def test_curseforge_by_author_without_an_exact_author_asks_once():
    http = FakeHttp({cf_search(searchFilter="rogue"): {"data": [cf_mod(1, "Rogue Bars", "vallendei", 5)]}})
    assert CurseForge(http, {"api_key": "k"}).by_author("rogue", ctx()) == []
    assert len(http.requests) == 1


def test_curseforge_by_author_uses_the_game_version_type():
    vt = 88568  # Forever
    http = FakeHttp({
        cf_search(vt, searchFilter="DannyJ88"): {"data": [cf_mod(1, "GoldGuideForever", "DannyJ88", 3, vt)]},
        cf_search(vt, authorId=3): {"data": [cf_mod(1, "GoldGuideForever", "DannyJ88", 3, vt)]},
    })
    [r] = CurseForge(http, {"api_key": "k"}).by_author("DannyJ88", ctx("forever", (1, 60, 1)))
    assert r.compatible


# --- WoWInterface ---------------------------------------------------------------

def test_wowinterface_by_author_matches_the_author_field():
    filelist = FILELIST + [
        {"UID": "6", "UIName": "BugSack", "UIAuthorName": "Funkydude", "UIDownloadTotal": "900",
         "UICompatibility": [{"version": "12.1.0"}], "UIDir": ["BugSack"]},
        {"UID": "5", "UIName": "Old", "UIAuthorName": "funkydude", "UIDownloadTotal": "9",
         "UICompatibility": [{"version": "1.15.8"}], "UIDir": ["Old"]},
    ]
    p = WoWInterface(FakeHttp({f"{WOWI}/filelist.json": filelist}), {})
    # Case ignored, most downloaded first, other game versions left out.
    assert [r.id for r in p.by_author("FUNKYDUDE", ctx())] == ["6", "5086"]
    assert p.by_author("funky", ctx()) == []


def test_providers_without_author_search_return_nothing():
    from omaforge.core.providers.stubs import Wago

    assert Wago(FakeHttp(), {}).by_author("x", ctx()) == []


# --- Manager and CLI ---------------------------------------------------------------

def manager(wow_root, tmp_path, responses):
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
    cfg["providers"]["curseforge"]["enabled"] = False
    return Manager(cfg=cfg, http=FakeHttp(responses), home=tmp_path / "home")


NINE = [gh_repo("ninepointlabs", "forever-rogue", description="Rogue helper for Forever"),
        gh_repo("ninepointlabs", "parzelles-addon")]
NINE_URL = f"{GH_SEARCH}user%3Aninepointlabs%20topic%3Awow-addon&sort=stars&per_page=100"


def test_manager_author_prefix_and_argument(wow_root, tmp_path):
    m = manager(wow_root, tmp_path, {f"{WOWI}/filelist.json": FILELIST, NINE_URL: {"items": NINE}})
    client = m.client("retail")
    for kwargs in ({"query": "author:ninepointlabs"}, {"query": "", "author": "ninepointlabs"}):
        results, errors = m.search(client, **kwargs)
        assert [r.id for r in results] == ["ninepointlabs/forever-rogue", "ninepointlabs/parzelles-addon"]
        assert errors == {}
    # Other words narrow the author's list.
    results, _ = m.search(client, "author:ninepointlabs rogue")
    assert [r.id for r in results] == ["ninepointlabs/forever-rogue"]
    # Only the author lookup runs, not a plain search for the text.
    assert not any("rogue%20topic" in u for u in m.http.requests)


def test_manager_bare_author_name_adds_their_addons(wow_root, tmp_path):
    plain = f"{GH_SEARCH}ninepointlabs%20topic%3Awow-addon&sort=stars&per_page=30"
    m = manager(wow_root, tmp_path, {f"{WOWI}/filelist.json": FILELIST, plain: {"items": []}, NINE_URL: {"items": NINE}})
    results, errors = m.search(m.client("retail"), "ninepointlabs")
    assert [r.id for r in results] == ["ninepointlabs/forever-rogue", "ninepointlabs/parzelles-addon"]
    assert errors == {}


def test_manager_bare_query_author_lookup_failure_is_quiet(wow_root, tmp_path):
    plain = f"{GH_SEARCH}bigwigs%20topic%3Awow-addon&sort=stars&per_page=30"
    m = manager(wow_root, tmp_path, {f"{WOWI}/filelist.json": FILELIST,
                                     plain: {"items": [gh_repo("BigWigsMods", "BigWigs")]}})
    m.http.status = 403  # the user:bigwigs lookup fails (rate limit)
    results, errors = m.search(m.client("retail"), "bigwigs")
    assert [r.id for r in results] == ["5086", "BigWigsMods/BigWigs"]
    assert errors == {}


def test_manager_exact_name_beats_earlier_providers(wow_root, tmp_path):
    plain = f"{GH_SEARCH}bar%20topic%3Awow-addon&sort=stars&per_page=30"
    m = manager(wow_root, tmp_path, {f"{WOWI}/filelist.json": FILELIST,
                                     plain: {"items": [gh_repo("someone", "Bar")]}})
    results, _ = m.search(m.client("retail"), "bar")
    # WoWInterface would have listed Bartender4 first; the exact name wins.
    assert [r.id for r in results] == ["someone/Bar", "11190"]


def test_manager_ordinary_query_unchanged(wow_root, tmp_path):
    plain = f"{GH_SEARCH}big%20topic%3Awow-addon&sort=stars&per_page=30"
    m = manager(wow_root, tmp_path, {f"{WOWI}/filelist.json": FILELIST,
                                     plain: {"items": [gh_repo("a", "BigThing"), gh_repo("b", "Bigger")]}})
    m.http.status = 422  # no GitHub account "big"
    results, errors = m.search(m.client("retail"), "big")
    assert [r.id for r in results] == ["5086", "a/BigThing", "b/Bigger"]
    assert errors == {}


def setup_cli(wow_root, monkeypatch, responses):
    cfg = config.load()
    cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
    cfg["providers"]["curseforge"]["enabled"] = False
    config.save(cfg)
    http = FakeHttp(responses)
    import omaforge.core.manager as manager_mod

    monkeypatch.setattr(manager_mod, "Http", lambda offline=False: http)
    return http


def test_cli_author_flag_and_prefix(wow_root, capsys, monkeypatch):
    setup_cli(wow_root, monkeypatch, {f"{WOWI}/filelist.json": FILELIST, NINE_URL: {"items": NINE}})
    for argv in (["search", "-c", "retail", "--author", "ninepointlabs"],
                 ["search", "-c", "retail", "author:ninepointlabs"],
                 ["search", "-c", "retail", "-a", "ninepointlabs", "--json"]):
        assert cli.main(argv) == 0
        out = capsys.readouterr().out
        assert "ninepointlabs/forever-rogue" in out and "ninepointlabs/parzelles-addon" in out
    assert [r["id"] for r in json.loads(out)["results"]] == ["ninepointlabs/forever-rogue", "ninepointlabs/parzelles-addon"]


def test_cli_search_needs_a_query_or_author(wow_root, capsys, monkeypatch):
    setup_cli(wow_root, monkeypatch, {})
    assert cli.main(["search", "-c", "retail"]) == 1
    assert "--author" in capsys.readouterr().err


def test_cli_empty_author_search_explains_github(wow_root, capsys, monkeypatch):
    http = setup_cli(wow_root, monkeypatch, {f"{WOWI}/filelist.json": FILELIST})
    http.status = 422
    assert cli.main(["search", "-c", "retail", "--author", "nobody"]) == 0
    out = capsys.readouterr().out
    assert "no results" in out and "author search only finds" in out


def test_search_help_mentions_author(capsys):
    with pytest.raises(SystemExit):
        cli.main(["search", "--help"])
    out = capsys.readouterr().out
    assert "--author" in out and "author:NAME" in out


# --- App ---------------------------------------------------------------------------

def test_app_clicking_an_author_searches_their_addons(wow_root, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QObject, Qt, QtMsgType, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuick import QQuickWindow
    from PySide6.QtTest import QTest
    from shiboken6 import Shiboken
    from test_ui import wait

    from omaforge.ui.about import AppInfo
    from omaforge.ui.app import QML_DIR
    from omaforge.ui.backend import Backend
    from omaforge.ui.theme import Theme

    app = QGuiApplication.instance() or QGuiApplication(["omaforge-test"])
    filelist = FILELIST + [{"UID": "6", "UIName": "BugSack", "UIAuthorName": "funkydude", "UIDownloadTotal": "9",
                            "UICompatibility": [{"version": "12.1.0"}], "UIDir": ["BugSack"]}]
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
    for name, p in cfg["providers"].items():
        p["enabled"] = name == "wowinterface"
    m = Manager(cfg=cfg, http=FakeHttp({f"{WOWI}/filelist.json": filelist}), home=tmp_path / "home")

    messages = []

    def handler(kind, context, msg):
        if kind != QtMsgType.QtDebugMsg and (".qml" in (context.file or "") or ".qml" in msg):
            messages.append(msg)

    previous = qInstallMessageHandler(handler)
    try:
        theme, backend, info = Theme(), Backend(m), AppInfo()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("theme", theme)
        engine.rootContext().setContextProperty("backend", backend)
        engine.rootContext().setContextProperty("appInfo", info)
        engine.load(QML_DIR / "Main.qml")
        win = Shiboken.wrapInstance(Shiboken.getCppPointer(engine.rootObjects()[0])[0], QQuickWindow)
        wait(app, backend)
        win.setProperty("pageIndex", 2)
        backend.search("bigwigs", ["wowinterface"])
        wait(app, backend)
        assert [r["id"] for r in backend.searchResults] == ["5086"]

        def find(item, text):
            if item.property("text") == text and item.isVisible():
                return item
            for child in item.childItems():
                found = find(child, text)
                if found:
                    return found

        label = find(win.contentItem(), "by funkydude")
        assert label is not None
        author = next(c for c in label.childItems() if c.objectName() == "authorMouse")
        # The click area covers the name only, not the rest of the line.
        assert 0 < author.width() <= label.property("contentWidth") + 1 < label.width()
        QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, author.mapToScene(author.boundingRect().center()).toPoint())
        wait(app, backend)
        assert win.findChild(QObject, "searchQuery").property("text") == "author:funkydude"
        assert [r["id"] for r in backend.searchResults] == ["5086", "6"]  # most downloaded first
        assert not win.findChild(QObject, "details").property("visible")  # the click searched, it did not open details
        backend.shutdown()
    finally:
        qInstallMessageHandler(previous)
    assert messages == []
