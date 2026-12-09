"""The Downloads folder: finding addon zips, comparing them with what's installed, installing them."""

import copy
import io
import os
import stat
import zipfile
from pathlib import Path

import pytest
from conftest import FakeHttp, make_addon, make_zip

from omaforge import config
from omaforge.core import downloads as dl
from omaforge.core import install
from omaforge.core.install import ConflictError
from omaforge.core.manager import Manager, ManagerError


# Zip fixtures --------------------------------------------------------------
def toc(title, version, interface="120100", extra=""):
    return f"## Interface: {interface}\n## Title: {title}\n## Version: {version}\n{extra}"


def good_zip(version="2.0", interface="120100", extra="", lua="print(1)"):
    return make_zip({"Foo": {"Foo.toc": toc("Foo", version, interface, extra) + "Foo.lua\n", "Foo.lua": lua},
                     "Foo_Options": {"Foo_Options.toc": toc("Foo Options", version, interface, "## Dependencies: Foo\n")}})


def random_zip():
    return _zip({"readme.txt": "hello", "pics/cat.png": "png"})


def _zip(files: dict[str, str], symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def unsafe_zip():
    return _zip({"Evil/Evil.toc": toc("Evil", "1"), "../outside.lua": "x"})


def symlink_zip():
    return _zip({"Evil/Evil.toc": toc("Evil", "1")}, symlink="Evil/link.lua")


def damaged_zip():
    return good_zip()[:-60]  # cut off the central directory


def corrupt_member_zip():
    """A zip whose directory reads fine but whose data doesn't: fails only on extraction."""
    data = bytearray(make_zip({"Bar": {"Bar.toc": toc("Bar", "1"), "Bar.lua": "x" * 4000}}))
    i = data.find(b"x" * 64)
    if i < 0:  # compressed: damage the middle of the archive instead
        i = len(data) // 3
    data[i:i + 32] = b"\0" * 32
    return bytes(data)


class Env:
    def __init__(self, wow_root, tmp_path, offline=False):
        self.dl = tmp_path / "Downloads"
        self.dl.mkdir()
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
        cfg["downloads"]["folder"] = str(self.dl)
        for p in cfg["providers"].values():
            p["enabled"] = False
        self.http = FakeHttp()
        self.http.offline = offline
        self.m = Manager(cfg=cfg, http=self.http, home=tmp_path / "home")
        self.retail = self.m.client("retail")
        self.forever = self.m.client("forever")
        self.addons = self.retail.addons_dir

    def put(self, name, data: bytes) -> Path:
        p = self.dl / name
        p.write_bytes(data)
        return p

    def listing(self, client=None):
        return self.m.downloads(client or self.retail)


@pytest.fixture
def env(wow_root, tmp_path):
    return Env(wow_root, tmp_path)


# Where to look --------------------------------------------------------------
def test_downloads_dir_setting_xdg_and_fallback(tmp_path, monkeypatch):
    home = tmp_path / "h"
    assert dl.downloads_dir({"downloads": {"folder": "~/zips"}}, home) == Path(os.path.expanduser("~/zips"))
    monkeypatch.setenv("XDG_DOWNLOAD_DIR", str(tmp_path / "env-dl"))
    assert dl.downloads_dir({}, home) == tmp_path / "env-dl"
    monkeypatch.delenv("XDG_DOWNLOAD_DIR")
    cfgdir = tmp_path / "xdg" / "xdg_config_home"
    cfgdir.mkdir(parents=True, exist_ok=True)
    (cfgdir / "user-dirs.dirs").write_text('# comment\nXDG_DOWNLOAD_DIR="$HOME/Telechargements"\n')
    assert dl.downloads_dir({}, home) == home / "Telechargements"
    (cfgdir / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/"\n')  # disabled: points at home
    assert dl.downloads_dir({}, home) == home / "Downloads"
    (cfgdir / "user-dirs.dirs").unlink()
    assert dl.downloads_dir({"downloads": {"folder": "  "}}, home) == home / "Downloads"


# Listing ----------------------------------------------------------------------
def test_addon_zips_are_listed_and_others_skipped(env):
    env.put("Foo-2.0.zip", good_zip())
    env.put("wrapped.zip", make_zip({"Wrapped": {}}, prefix="Wrapped-1.0/"))
    env.put("holiday-photos.zip", random_zip())
    env.put("evil.zip", unsafe_zip())
    env.put("link.zip", symlink_zip())
    env.put("broken.zip", damaged_zip())
    env.put("notes.txt", b"not a zip")
    (env.dl / "folder.zip").mkdir()

    data = env.listing()
    assert data["folder"] == str(env.dl) and data["exists"]
    by_file = {z["file"]: z for z in data["zips"]}
    assert set(by_file) == {"Foo-2.0.zip", "wrapped.zip"}
    foo = by_file["Foo-2.0.zip"]
    assert (foo["title"], foo["version"], foo["folders"], foo["main_folder"]) == ("Foo", "2.0", ["Foo", "Foo_Options"], "Foo")
    assert foo["interfaces"] == [120100] and foo["status"] == dl.NEW
    assert by_file["wrapped.zip"]["folders"] == ["Wrapped"]
    reasons = {s["file"]: s["reason"] for s in data["skipped"]}
    assert set(reasons) == {"holiday-photos.zip", "evil.zip", "link.zip", "broken.zip"}
    assert "no addon folders" in reasons["holiday-photos.zip"]
    assert "unsafe path" in reasons["evil.zip"]
    assert "symlink" in reasons["link.zip"]
    assert "not a valid zip" in reasons["broken.zip"]


def test_missing_folder_lists_nothing(env):
    env.dl.rmdir()
    data = env.listing()
    assert data == {"folder": str(env.dl), "exists": False, "zips": [], "skipped": []}


def test_which_clients_a_zip_fits(env):
    env.put("retail.zip", good_zip(interface="120100"))
    env.put("forever.zip", make_zip({"Old": {"Old.toc": toc("Old", "1", "16001")}}))
    env.put("multi.zip", make_zip({"Multi": {"Multi.toc": toc("Multi", "1", "120100"),
                                             "Multi_Camelot.toc": toc("Multi", "1", "16001")}}))
    env.put("mainline-only.zip", make_zip({"Main": {"Main_Mainline.toc": toc("Main", "1", "120100")}}))
    fits = {z["file"]: [c["label"] for c in z["clients"]] for z in env.listing()["zips"]}
    assert fits == {"retail.zip": ["Retail"], "forever.zip": ["Forever Beta"],
                    "multi.zip": ["Forever Beta", "Retail"], "mainline-only.zip": ["Retail"]}
    rows = {z["file"]: z for z in env.listing()["zips"]}
    assert rows["forever.zip"]["target"] == {"key": env.forever.key, "label": "Forever Beta", "fits": True}
    assert rows["retail.zip"]["target"]["key"] == env.retail.key and rows["retail.zip"]["fits"]


def test_status_against_installed(env):
    env.put("Foo.zip", good_zip("2.0"))
    assert env.listing()["zips"][0]["status"] == dl.NEW

    make_addon(env.addons, "Foo", toc("Foo", "1.0") + "Foo.lua\n", {"Foo.lua": "old"})
    z = env.listing()["zips"][0]
    assert (z["status"], z["installed_version"], z["key"], z["managed"]) == (dl.UPDATE, "1.0", None, False)

    make_addon(env.addons, "Foo", toc("Foo", "3.0") + "Foo.lua\n", {"Foo.lua": "new"})
    assert env.listing()["zips"][0]["status"] == dl.OLDER

    # The same version and the same files: already installed (by fingerprint).
    env.m.install_zip(env.retail, env.dl / "Foo.zip")
    assert env.listing()["zips"][0]["status"] == dl.INSTALLED
    # The same version string, but other files.
    (env.addons / "Foo/Foo.lua").write_text("edited")
    assert env.listing()["zips"][0]["status"] == dl.DIFFERENT


def test_match_by_toc_project_id_when_folders_are_renamed(env):
    make_addon(env.addons, "OldName", toc("Old", "1.0", extra="## X-Curse-Project-ID: 42\n"))
    env.put("New.zip", make_zip({"NewName": {"NewName.toc": toc("New", "2.0", extra="## X-Curse-Project-ID: 42\n")}}))
    z = env.listing()["zips"][0]
    assert (z["status"], z["installed_folders"], z["key"]) == (dl.UPDATE, ["OldName"], "curseforge:42")


def test_listing_never_touches_the_zips(env):
    paths = [env.put("Foo.zip", good_zip()), env.put("evil.zip", unsafe_zip())]
    make_addon(env.addons, "Foo", toc("Foo", "2.0"))  # forces a fingerprint comparison
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths]
    env.listing()
    assert [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths] == before
    assert sorted(os.listdir(env.dl)) == ["Foo.zip", "evil.zip"]


# Installing -------------------------------------------------------------------
def test_install_zip_records_toc_source_and_leaves_the_zip(env):
    z = env.put("Foo-2.0.zip", good_zip(extra="## X-Curse-Project-ID: 777\n"))
    before = (z.read_bytes(), z.stat().st_mtime_ns)
    rec = env.m.install_zip(env.retail, z)
    assert (z.read_bytes(), z.stat().st_mtime_ns) == before
    assert rec["folders"] == ["Foo", "Foo_Options"] and rec["version"] == "2.0" and rec["recorded"]
    assert (rec["provider"], rec["id"], rec["source"], rec["filename"]) == ("curseforge", "777", "zip", "Foo-2.0.zip")
    [a] = env.m.installed(env.retail)
    assert (a.key, a.managed, a.version) == ("curseforge:777", True, "2.0")
    assert (env.addons / "Foo/Foo.lua").read_text() == "print(1)"


def test_install_zip_without_source_is_not_recorded(env):
    rec = env.m.install_zip(env.retail, env.put("Foo.zip", good_zip()))
    assert not rec["recorded"]
    assert env.m.state.addons(env.retail.key) == {}
    assert [a.key for a in env.m.installed(env.retail)] == ["local:Foo"]


def test_install_zip_updates_a_managed_addon_and_drops_old_folders(env):
    env.m.install_zip(env.retail, env.put("v1.zip", make_zip({
        "Foo": {"Foo.toc": toc("Foo", "1.0", extra="## X-WoWI-ID: 5\n")}, "Foo_Old": {}})))
    assert sorted(os.listdir(env.addons)) == ["Foo", "Foo_Old"]
    rec = env.m.install_zip(env.retail, env.put("v2.zip", make_zip({"Foo": {"Foo.toc": toc("Foo", "2.0", extra="## X-WoWI-ID: 5\n")}})))
    assert rec["replaced"] == "1.0" and rec["version"] == "2.0"
    assert sorted(os.listdir(env.addons)) == ["Foo"]
    assert env.m.state.record(env.retail.key, "wowinterface:5")["folders"] == ["Foo"]


def test_unmanaged_guesswork_folders_are_not_removed(env):
    make_addon(env.addons, "Foo", toc("Foo", "1.0"))
    make_addon(env.addons, "Foo_Extra", toc("Foo Extra", "1.0", extra="## Dependencies: Foo\n"))
    env.m.install_zip(env.retail, env.put("Foo.zip", make_zip({"Foo": {"Foo.toc": toc("Foo", "2.0")}})))
    assert sorted(os.listdir(env.addons)) == ["Foo", "Foo_Extra"]


def test_mismatched_client_needs_force(env):
    z = env.put("old.zip", make_zip({"Old": {"Old.toc": toc("Old", "1", "16001")}}))
    with pytest.raises(ManagerError, match="isn't built for Retail.*--force"):
        env.m.install_zip(env.retail, z)
    assert not (env.addons / "Old").exists()
    rec = env.m.install_zip(env.retail, z, any_client=True)
    assert rec["compat"] == "mismatch" and (env.addons / "Old").is_dir()


def test_folders_owned_by_another_addon_need_force(env):
    env.m.install_zip(env.retail, env.put("a.zip", make_zip({"Shared": {"Shared.toc": toc("A", "1", extra="## X-Curse-Project-ID: 1\n")}})))
    other = env.put("b.zip", make_zip({"Shared": {"Shared.toc": toc("B", "1")}, "B": {"B.toc": toc("B", "1", extra="## X-Curse-Project-ID: 2\n")}}))
    with pytest.raises(ConflictError):
        env.m.install_zip(env.retail, other)
    env.m.install_zip(env.retail, other, force=True)
    assert env.m.state.record(env.retail.key, "curseforge:1") is None  # its only folder was taken over
    assert env.m.state.record(env.retail.key, "curseforge:2")["folders"] == ["B", "Shared"]


@pytest.mark.parametrize("maker,message", [(unsafe_zip, "unsafe path"), (symlink_zip, "symlink"),
                                           (damaged_zip, "not a valid zip"), (random_zip, "no addon folders")])
def test_bad_zips_give_clean_errors_and_change_nothing(env, maker, message):
    make_addon(env.addons, "Foo", toc("Foo", "1.0"))
    z = env.put("bad.zip", maker())
    before = z.read_bytes()
    with pytest.raises(ManagerError, match=message):
        env.m.install_zip(env.retail, z)
    assert z.read_bytes() == before
    assert os.listdir(env.addons) == ["Foo"] and "1.0" in (env.addons / "Foo/Foo.toc").read_text()


def test_corrupt_member_data_is_a_clean_install_error(env):
    z = env.put("bad.zip", corrupt_member_zip())
    with pytest.raises(install.InstallError, match="not a valid zip"):
        env.m.install_zip(env.retail, z)
    assert not (env.addons / "Bar").exists()
    assert not list(env.addons.parent.glob(".omaforge-*"))


def test_failed_install_keeps_the_old_version(env, monkeypatch):
    env.m.install_zip(env.retail, env.put("v1.zip", good_zip("1.0", lua="v1")))
    real = os.rename
    calls = []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) == 3:  # after Foo was swapped in: the second folder fails
            raise OSError(28, "No space left on device")
        return real(src, dst)

    monkeypatch.setattr(install.os, "rename", flaky)
    with pytest.raises(install.InstallError, match="rolled back"):
        env.m.install_zip(env.retail, env.put("v2.zip", good_zip("2.0", lua="v2")))
    monkeypatch.setattr(install.os, "rename", real)
    assert (env.addons / "Foo/Foo.lua").read_text() == "v1"
    assert "1.0" in (env.addons / "Foo_Options/Foo_Options.toc").read_text()
    assert (env.dl / "v2.zip").exists()


def test_missing_file(env):
    with pytest.raises(ManagerError, match="no such file"):
        env.m.install_zip(env.retail, env.dl / "nope.zip")


def test_works_offline_without_any_request(wow_root, tmp_path):
    env = Env(wow_root, tmp_path, offline=True)
    env.put("Foo.zip", good_zip(extra="## X-Curse-Project-ID: 9\n"))
    assert env.listing()["zips"][0]["status"] == dl.NEW
    env.m.install_zip(env.retail, env.dl / "Foo.zip")
    assert env.listing()["zips"][0]["status"] == dl.INSTALLED
    assert env.http.requests == []


def test_compare_versions():
    assert dl.compare_versions("2.0", "1.9") == 1
    assert dl.compare_versions("v1.2", "1.2") == 0
    assert dl.compare_versions("1.2.10", "1.2.9") == 1
    assert dl.compare_versions("r100", "r99") == 1
    assert dl.compare_versions("beta", "1.0") is None
    assert dl.compare_versions("", "1.0") is None
