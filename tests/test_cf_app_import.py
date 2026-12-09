"""Reading the CurseForge app's AddonGameInstance.json and tracking what it installed."""

import copy
import json
import shutil
from pathlib import Path

import pytest
from conftest import FIXTURES, FakeHttp, make_addon

from omaforge import config
from omaforge.core import cf_app_import as cfi
from omaforge.core.manager import Manager, ManagerError
from omaforge.core.providers.fingerprint import folder_fingerprint

SOURCE = FIXTURES / "curseforge/AddonGameInstance.json"


def toc(title, version, extra=""):
    return f"## Interface: 120100\n## Title: {title}\n## Version: {version}\n{extra}"


class Env:
    def __init__(self, wow_root, tmp_path):
        self.root = wow_root
        self.prefix = wow_root.parents[2]  # .../prefix (wow_root is prefix/drive_c/Program Files (x86)/World of Warcraft)
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
        for p in cfg["providers"].values():
            p["enabled"] = False
        self.http = FakeHttp()
        self.m = Manager(cfg=cfg, http=self.http, home=tmp_path / "home")
        self.retail = self.m.client("retail")
        self.forever = self.m.client("forever")
        self.addons = self.retail.addons_dir
        # The app's file where it lives inside the Wine prefix.
        self.file = self.prefix / "drive_c/users/tim/AppData/Roaming" / cfi.RELATIVE
        self.file.parent.mkdir(parents=True)
        shutil.copy(SOURCE, self.file)
        make_addon(self.addons, "DBM-Core", toc("DBM Core", "12.0.5", "## X-Curse-Project-ID: 3358\n"))
        make_addon(self.addons, "DBM-GUI", toc("DBM GUI", "12.0.5", "## Dependencies: DBM-Core\n"))
        make_addon(self.addons, "Pawn", toc("Pawn", "2.14.8"))
        make_addon(self.addons, "SharedFolder", toc("Shared", "1", "## X-Curse-Project-ID: 777\n"))
        make_addon(self.addons, "Details", toc("Details", "20260915"))

    def state_bytes(self) -> bytes:
        p = self.m.state.path
        return p.read_bytes() if p.exists() else b""


@pytest.fixture
def env(wow_root, tmp_path):
    return Env(wow_root, tmp_path)


def rows_by_name(res, client):
    group = next(g for g in res["clients"] if g["client"] == client.key)
    return {r["name"]: r for r in group["rows"]}


def test_parse_ignores_unknown_fields_and_bad_entries():
    instances = cfi.load(SOURCE)
    assert [i.install_path for i in instances] == [
        "C:\\Program Files (x86)\\World of Warcraft\\_retail_\\",
        "D:\\Games\\World of Warcraft\\_classic_beta_",
        "C:\\Games\\Somewhere Else\\_ptr_\\"]
    retail = instances[0]
    assert [a.addon_id for a in retail.addons] == ["3358", "4646", "999", "1234", "61284"]
    dbm = retail.addons[0]
    assert (dbm.name, dbm.version, dbm.folders, dbm.file_id, dbm.channel) == (
        "Deadly Boss Mods (DBM)", "12.0.5", ["DBM-Core", "DBM-GUI"], "5001", "stable")
    assert retail.addons[3].channel == "beta"
    assert retail.addons[4].fingerprints == {"Details": 1}


def test_other_shapes_and_bad_files(tmp_path):
    one = {"InstallPath": "/games/wow/_retail_", "InstalledAddons": [{"AddonId": "12", "InstalledFile": {"FileName": "A-1.0.zip"}}]}
    assert cfi.parse(one)[0].addons[0].addon_id == "12"
    assert cfi.parse({"instances": [one], "version": 3})[0].addons[0].version == "1.0"
    with pytest.raises(cfi.CfImportError, match="unrecognised format"):
        cfi.parse({"version": 2, "things": [1, 2]})
    with pytest.raises(cfi.CfImportError, match="damaged, not valid JSON"):
        cfi.load(FIXTURES / "curseforge/AddonGameInstance.damaged.json")
    with pytest.raises(cfi.CfImportError, match="not found"):
        cfi.load(tmp_path / "nope.json")
    binary = tmp_path / "bin.json"
    binary.write_bytes(b"\xff\xfe\x00garbage")
    with pytest.raises(cfi.CfImportError, match="not UTF-8"):
        cfi.load(binary)
    bom = tmp_path / "bom.json"
    bom.write_bytes(b"\xef\xbb\xbf" + json.dumps([one]).encode())
    assert len(cfi.load(bom)) == 1


def test_finds_the_file_natively_and_in_wine_prefixes(env, tmp_path, monkeypatch):
    assert env.m.curseforge_app_files() == [env.file]
    native = Path(str(tmp_path / "xdg" / "xdg_config_home")) / cfi.RELATIVE
    native.parent.mkdir(parents=True)
    native.write_text("[]")
    assert env.m.curseforge_app_files() == [native, env.file]


def test_client_mapping(env):
    clients = env.m.clients()
    assert cfi.map_client("C:\\Program Files (x86)\\World of Warcraft\\_retail_\\", clients, env.file) == env.retail
    # In another prefix or on another drive: matched by "World of Warcraft\_classic_beta_".
    assert cfi.map_client("D:\\Games\\World of Warcraft\\_classic_beta_", clients, env.file) == env.forever
    assert cfi.map_client("c:/program files (x86)/world of warcraft/_retail_/Interface/AddOns", clients, env.file) == env.retail
    assert cfi.map_client(str(env.retail.path), clients, None) == env.retail  # a native Linux path
    assert cfi.map_client("Z:" + str(env.retail.path).replace("/", "\\"), clients, env.file) == env.retail
    assert cfi.map_client("C:\\Games\\Somewhere Else\\_ptr_\\", clients, env.file) is None
    assert cfi.map_client("", clients, env.file) is None


def test_preview_then_apply_and_again(env):
    env.m.set_pref(env.retail, "curseforge:4646", pinned=True)
    prefs_before = copy.deepcopy(env.m.state.client(env.retail.key)["prefs"])
    before_state = env.state_bytes()

    res = env.m.import_curseforge(file=env.file, apply=False)
    assert res["dry_run"] and res["applied"] == 0 and res["source"] == str(env.file)
    assert env.state_bytes() == before_state
    rows = rows_by_name(res, env.retail)
    assert {n: r["status"] for n, r in rows.items()} == {
        "Deadly Boss Mods (DBM)": cfi.WILL_TRACK, "Pawn": cfi.WILL_TRACK, "Gone Addon": cfi.NOT_ON_DISK,
        "Clash": cfi.CONFLICT, "Details! Damage Meter": cfi.WILL_TRACK}
    assert rows["Gone Addon"]["missing"] == ["GoneAddon"]
    assert "777" in rows["Clash"]["reason"]
    # The app's fingerprint doesn't match the files: the TOC version is the truth.
    assert rows["Details! Damage Meter"]["version"] == "20260915" and "differ" in rows["Details! Damage Meter"]["reason"]
    assert rows_by_name(res, env.forever)["Pawn"]["status"] == cfi.NOT_ON_DISK
    assert [u["install_path"] for u in res["unmapped"]] == ["C:\\Games\\Somewhere Else\\_ptr_\\"]
    assert res["counts"] == {"will track": 3, "not on disk": 2, "conflict": 1}

    res = env.m.import_curseforge(file=env.file, apply=True)
    assert res["applied"] == 3
    recs = env.m.state.addons(env.retail.key)
    assert set(recs) == {"curseforge:3358", "curseforge:4646", "curseforge:61284"}
    assert recs["curseforge:3358"]["folders"] == ["DBM-Core", "DBM-GUI"] and recs["curseforge:3358"]["version"] == "12.0.5"
    assert recs["curseforge:3358"]["source"] == "curseforge-app"
    assert env.m.state.client(env.retail.key)["prefs"] == prefs_before  # pin left alone, nothing added
    by_key = {a.key: a for a in env.m.installed(env.retail)}
    assert by_key["curseforge:3358"].managed and by_key["curseforge:3358"].folders == ["DBM-Core", "DBM-GUI"]
    assert by_key["curseforge:4646"].pinned and by_key["curseforge:4646"].version == "2.14.8"

    # Again: nothing changes, not even the bytes of state.json.
    after = env.state_bytes()
    res = env.m.import_curseforge(file=env.file, apply=True)
    assert res["applied"] == 0 and env.state_bytes() == after
    assert {r["status"] for r in rows_by_name(res, env.retail).values()} == {cfi.TRACKED, cfi.NOT_ON_DISK, cfi.CONFLICT}
    assert env.http.requests == []  # offline-safe: no network at all


def test_source_file_is_only_read(env):
    before = (env.file.read_bytes(), env.file.stat().st_mtime_ns)
    env.m.import_curseforge(apply=False)
    env.m.import_curseforge(apply=True)
    assert (env.file.read_bytes(), env.file.stat().st_mtime_ns) == before
    assert sorted(p.name for p in env.file.parent.iterdir()) == [cfi.FILE_NAME]


def test_matching_fingerprint_keeps_the_apps_version(env):
    data = json.loads(SOURCE.read_text())
    details = data[0]["installedAddons"][4]
    details["installedFile"]["modules"][0]["fingerprint"] = folder_fingerprint(env.addons / "Details")
    env.file.write_text(json.dumps(data))
    row = rows_by_name(env.m.import_curseforge(file=env.file), env.retail)["Details! Damage Meter"]
    assert (row["version"], row["reason"]) == ("20260901", "")


def test_folders_tracked_by_omaforge_are_a_conflict(env):
    env.m.state.reload()
    with env.m.state.transaction() as st:
        st.set_record(env.retail.key, "github:o/Pawn", {"provider": "github", "id": "o/Pawn", "name": "Pawn",
                                                       "version": "v1", "folders": ["Pawn"]})
    row = rows_by_name(env.m.import_curseforge(file=env.file, apply=True), env.retail)["Pawn"]
    assert row["status"] == cfi.CONFLICT and "github:o/Pawn" in row["reason"]
    assert env.m.state.record(env.retail.key, "curseforge:4646") is None


def test_toc_id_finds_renamed_folders(env):
    data = [{"installPath": "C:\\Program Files (x86)\\World of Warcraft\\_retail_",
             "installedAddons": [{"addonID": 3358, "name": "DBM", "installedFile": {"displayName": "DBM-12.0.5"}}]}]
    env.file.write_text(json.dumps(data))
    row = rows_by_name(env.m.import_curseforge(file=env.file), env.retail)["DBM"]
    assert (row["status"], row["folders"]) == (cfi.WILL_TRACK, ["DBM-Core"])


def test_client_filter_and_errors(env, tmp_path):
    res = env.m.import_curseforge(env.forever, file=env.file)
    assert [g["client"] for g in res["clients"]] == [env.forever.key]
    with pytest.raises(ManagerError, match="damaged"):
        env.m.import_curseforge(file=FIXTURES / "curseforge/AddonGameInstance.damaged.json")
    env.file.unlink()
    with pytest.raises(ManagerError, match="not found.*--file"):
        env.m.import_curseforge()
