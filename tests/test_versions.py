"""Version history and rollback of an installed addon."""

import copy
import json

import pytest
from conftest import FakeHttp, make_zip
from test_manager import GH, World, github_release

from omaforge import config
from omaforge.core import install
from omaforge.core.http import Http, HttpError
from omaforge.core.manager import Manager, ManagerError
from omaforge.core.providers import curseforge as cfmod
from omaforge.core.providers.github import GitHub

CF = cfmod.API


def publish(world, tag, day, prerelease=False):
    rel, js, files = github_release(tag, ["Foo"])
    rel["published_at"] = f"2026-10-{day:02}T12:00:00Z"
    rel["prerelease"] = prerelease
    world.releases.insert(0, rel)
    world.http.responses[f"{GH}/repos/o/Foo/releases?per_page=15"] = world.releases
    world.http.responses.update(js)
    world.http.files.update(files)


@pytest.fixture
def world(wow_root, tmp_path):
    w = World(wow_root, tmp_path)
    publish(w, "v1", 1)
    publish(w, "v2", 2)
    publish(w, "v3-beta", 3, prerelease=True)
    publish(w, "v3", 4)
    w.m.install(w.retail, "github", "o/Foo")
    return w


def foo(world):
    return (world.addons / "Foo/v.lua").read_text()


def test_versions_newest_first_with_installed_and_latest(world):
    info = world.m.versions(world.retail, "github:o/Foo")
    assert info["history"] and info["installed"] == "v3" and info["channel"] == "stable"
    assert [v["version"] for v in info["versions"]] == ["v3", "v3-beta", "v2", "v1"]
    assert [v["id"] for v in info["versions"]] == ["v3", "v3-beta", "v2", "v1"]
    assert [v["installed"] for v in info["versions"]] == [True, False, False, False]
    assert [v["latest"] for v in info["versions"]] == [True, False, False, False]
    assert info["versions"][1]["channel"] == "beta"
    assert not any(v["blocked"] for v in info["versions"])


def test_rollback_installs_and_pins(world):
    res = world.m.install_version(world.retail, "github:o/Foo", "v1")
    assert foo(world) == "v1"
    assert res["pinned"] and not res["latest"] and res["previous"] == "v3"
    assert res["backup"] and res["backup"]["reason"] == "before-version-change"
    [a] = world.m.installed(world.retail)
    assert (a.version, a.pinned) == ("v1", True)
    info = world.m.versions(world.retail, "github:o/Foo")
    assert [v["version"] for v in info["versions"] if v["installed"]] == ["v1"]
    # Update all leaves it alone because it is pinned.
    assert world.m.update(world.retail).results == []
    assert foo(world) == "v1"


def test_install_by_version_text_and_back_to_latest_keeps_the_pin(world):
    world.m.install_version(world.retail, "github:o/Foo", "2")  # matches "v2"
    assert foo(world) == "v2"
    res = world.m.install_version(world.retail, "github:o/Foo", "v3")
    assert res["latest"] and not res["pinned"] and res["was_pinned"]
    assert foo(world) == "v3" and world.m.installed(world.retail)[0].pinned  # pinned before, still pinned


def test_no_pin_and_no_backup(world):
    world.m.cfg["backups"]["before_bulk_update"] = False
    res = world.m.install_version(world.retail, "github:o/Foo", "v2", pin=False)
    assert not res["pinned"] and res["backup"] is None
    assert not world.m.installed(world.retail)[0].pinned
    # Not pinned, so Update all brings it back to the latest.
    assert [r.new for r in world.m.update(world.retail).results] == ["v3"]


def test_failed_rollback_keeps_the_current_version(world, monkeypatch):
    real = install.os.rename

    def broken(src, dst):
        if "stage" in str(src):
            raise OSError(13, "Permission denied")
        return real(src, dst)

    monkeypatch.setattr(install.os, "rename", broken)
    with pytest.raises(install.InstallError, match="rolled back"):
        world.m.install_version(world.retail, "github:o/Foo", "v1")
    monkeypatch.setattr(install.os, "rename", real)
    assert foo(world) == "v3"
    [a] = world.m.installed(world.retail)
    assert (a.version, a.pinned) == ("v3", False)


def test_ignored_addon_still_lists_versions_and_stays_ignored(world):
    world.m.set_pref(world.retail, "github:o/Foo", ignored=True)
    assert world.m.versions(world.retail, "github:o/Foo")["ignored"]
    world.m.install_version(world.retail, "github:o/Foo", "v2")
    [a] = world.m.installed(world.retail)
    assert a.ignored and a.pinned


def test_unknown_release_and_unknown_addon(world):
    with pytest.raises(ManagerError, match="no release 'v9'"):
        world.m.install_version(world.retail, "github:o/Foo", "v9")
    with pytest.raises(ManagerError, match="not installed"):
        world.m.versions(world.retail, "github:o/Nope")


def test_wowinterface_has_no_history(wow_root, tmp_path):
    from omaforge.core.providers.wowinterface import API as WOWI

    detail = {"UID": "5086", "UIName": "Foo", "UIVersion": "1.0", "UIDownload": "https://wowi/foo.zip",
              "UIFileName": "Foo.zip", "UICompatibility": [{"version": "12.1.0", "name": "Retail"}], "UIDir": ["Foo"]}
    http = FakeHttp({f"{WOWI}/filedetails/5086.json": [detail], f"{WOWI}/filelist.json": [detail]},
                    {"https://wowi/foo.zip": make_zip({"Foo": {}})})
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
    m = Manager(cfg=cfg, http=http, home=tmp_path / "home")
    retail = m.client("retail")
    m.install(retail, "wowinterface", "5086")
    info = m.versions(retail, "wowinterface:5086")
    assert not info["history"] and info["versions"] == [] and "no version history" in info["note"]
    with pytest.raises(ManagerError, match="no version history"):
        m.install_version(retail, "wowinterface:5086", "1.0")


def cf_file(fid, name, day, url="https://edge/x.zip", rtype=1):
    return {"id": fid, "displayName": name, "fileName": f"{name}.zip", "releaseType": rtype,
            "fileDate": f"2026-10-{day:02}T00:00:00Z", "downloadUrl": url, "isAvailable": True}


def test_curseforge_blocked_files_are_marked_and_refused(wow_root, tmp_path):
    files = f"{CF}/mods/61284/files?gameVersionTypeId=517&pageSize=50"
    http = FakeHttp({files: {"data": [cf_file(3, "Details-3", 3, url=None), cf_file(2, "Details-2", 2),
                                      cf_file(1, "Details-1", 1, url=None)]}},
                    {"https://edge/x.zip": make_zip({"Details": {}})})
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
    cfg["providers"]["curseforge"]["api_key"] = "k"
    m = Manager(cfg=cfg, http=http, home=tmp_path / "home")
    retail = m.client("retail")
    # Installed by hand earlier and recorded as CurseForge 61284 at version 2.
    with m.state.transaction() as st:
        st.set_record(retail.key, "curseforge:61284", {"provider": "curseforge", "id": "61284", "name": "Details",
                                                        "version": "2", "folders": ["Details"], "filename": "Details-2.zip"})
    (retail.addons_dir / "Details").mkdir(parents=True)
    (retail.addons_dir / "Details/Details.toc").write_text("## Title: Details\n")
    info = m.versions(retail, "curseforge:61284")
    assert [(v["id"], v["installed"], v["latest"], v["blocked"]) for v in info["versions"]] == [
        ("3", False, True, True), ("2", True, False, False), ("1", False, False, True)]
    assert "curseforge.com" in info["versions"][0]["reason"]
    http.status = 403
    with pytest.raises(ManagerError, match="does not allow downloads.*curseforge.com"):
        m.install_version(retail, "curseforge:61284", "1")
    # When the per-file lookup gives a URL after all, it installs.
    http.responses[f"{CF}/mods/61284/files/1/download-url"] = {"data": "https://edge/x.zip"}
    res = m.install_version(retail, "curseforge:61284", "1")
    assert res["record"]["version"] == "1" and res["pinned"]


def test_offline_uses_cached_lists_only(wow_root, tmp_path):
    w = World(wow_root, tmp_path)
    for tag, day in (("v1", 1), ("v2", 2)):
        publish(w, tag, day)
    w.m.install(w.retail, "github", "o/Foo")
    # The same answers, cached on disk, through the real HTTP client in offline mode.
    http = Http(cache_dir=tmp_path / "cache", offline=True)
    headers = GitHub(http, {})._headers()
    for url, body in w.http.responses.items():
        http._write_cache(url, headers if url.startswith(GH) else {}, json.dumps(body).encode(), {})
    m = Manager(cfg=w.m.cfg, state=w.m.state, http=http, home=tmp_path / "home")
    info = m.versions(m.client("retail"), "github:o/Foo")
    assert [v["version"] for v in info["versions"]] == ["v2", "v1"]
    with pytest.raises(HttpError, match="offline"):
        m.install_version(m.client("retail"), "github:o/Foo", "v1")  # the zip itself is never cached
    assert (w.addons / "Foo/v.lua").read_text() == "v2"
    del w.http.responses[f"{GH}/repos/o/Foo/releases?per_page=15"]
    http2 = Http(cache_dir=tmp_path / "empty", offline=True)
    with pytest.raises(HttpError, match="nothing cached"):
        Manager(cfg=w.m.cfg, state=w.m.state, http=http2, home=tmp_path / "home").versions(m.client("retail"), "github:o/Foo")
