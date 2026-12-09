"""The Downloads tab, drop-to-install, the Versions dialog and the CurseForge app import, against the real QML offscreen."""

import copy
import os
import shutil

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from conftest import FIXTURES, FakeHttp, make_addon, make_zip  # noqa: E402
from PySide6.QtCore import Q_ARG, QMetaObject, QObject, Qt, QUrl, qInstallMessageHandler  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQuick import QQuickItem  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from test_manager import World  # noqa: E402
from test_ui import _load, _qml_messages, _visible, wait  # noqa: E402
from test_versions import publish  # noqa: E402

from omaforge import config  # noqa: E402
from omaforge.core import cf_app_import as cfi  # noqa: E402
from omaforge.core.manager import Manager  # noqa: E402
from omaforge.ui.backend import Backend  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QGuiApplication.instance() or QGuiApplication(["omaforge-test"])


def toc(title, version, interface="120100", extra=""):
    return f"## Interface: {interface}\n## Title: {title}\n## Version: {version}\n{extra}"


@pytest.fixture
def ui(app):
    messages, previous = _qml_messages()
    held = []

    def start(manager, width=1400):
        backend = Backend(manager)
        engine, win = _load(backend)
        held.append((backend, engine, win))
        win.setProperty("width", width)
        win.setProperty("height", 760)
        wait(app, backend)
        win.grabWindow()
        return backend, win

    yield start
    for backend, _, _ in held:
        backend.shutdown()
    qInstallMessageHandler(previous)
    assert messages == []


def plain_manager(wow_root, tmp_path, http=None):
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["roots"] = {"paths": [str(wow_root)], "autodetect": False}
    for p in cfg["providers"].values():
        p["enabled"] = False
    return Manager(cfg=cfg, http=http or FakeHttp(), home=tmp_path / "home")


def settle(app, backend, win):
    wait(app, backend)
    win.grabWindow()
    wait(app, backend)


def click(app, backend, win, item):
    QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
    settle(app, backend, win)


def tab_texts(win):
    return [i.property("text") for i in _visible(win.contentItem()) if isinstance(i.property("text"), str)]


def test_downloads_tab_badge_list_and_install(app, ui, wow_root, tmp_path):
    folder = tmp_path / "xdg" / "downloads"
    folder.mkdir(parents=True)
    (folder / "Foo-2.0.zip").write_bytes(make_zip({"Foo": {"Foo.toc": toc("Foo", "2.0")}}))
    (folder / "Old-1.zip").write_bytes(make_zip({"Old": {"Old.toc": toc("Old", "1", "16001")}}))
    (folder / "photos.zip").write_bytes(make_zip({}))
    make_addon(wow_root / "_retail_/Interface/AddOns", "Foo", toc("Foo", "1.0"))
    backend, win = ui(plain_manager(wow_root, tmp_path))
    assert backend.downloadsFolder == str(folder)
    assert backend.downloadCount == 2
    assert "Downloads  2" in tab_texts(win)

    win.setProperty("pageIndex", 5)
    settle(app, backend, win)
    rows = {z["file"]: z for z in backend.downloads}
    assert (rows["Foo-2.0.zip"]["status"], rows["Old-1.zip"]["target"]["label"]) == ("update", "Forever Beta")
    buttons = [i.property("text") for i in _visible(win.contentItem()) if i.objectName() == "installZip"]
    assert sorted(buttons) == ["Install to Forever Beta", "Install to Retail"]
    assert any("1 other zip skipped" in t for t in tab_texts(win))

    button = next(i for i in _visible(win.contentItem()) if i.objectName() == "installZip"
                  and i.property("text") == "Install to Retail")
    QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, button.mapToScene(button.boundingRect().center()).toPoint())
    settle(app, backend, win)
    assert "2.0" in (wow_root / "_retail_/Interface/AddOns/Foo/Foo.toc").read_text()
    assert {z["file"]: z["status"] for z in backend.downloads}["Foo-2.0.zip"] == "installed"
    assert backend.downloadCount == 1 and (folder / "Foo-2.0.zip").exists()


def test_drop_installs_or_asks_on_a_mismatch(app, ui, wow_root, tmp_path):
    drops = tmp_path / "elsewhere"
    drops.mkdir()
    good = drops / "Good.zip"
    good.write_bytes(make_zip({"Good": {"Good.toc": toc("Good", "1")}}))
    old = drops / "Old.zip"
    old.write_bytes(make_zip({"Old": {"Old.toc": toc("Old", "1", "16001")}}))
    backend, win = ui(plain_manager(wow_root, tmp_path))
    asked = []
    backend.zipNeedsConfirm.connect(lambda *a: asked.append(a))
    toasts = []
    backend.toast.connect(lambda kind, msg: toasts.append((kind, msg)))

    backend.dropZips([QUrl.fromLocalFile(str(good)), QUrl.fromLocalFile(str(drops / "notes.txt"))])
    settle(app, backend, win)
    assert (wow_root / "_retail_/Interface/AddOns/Good").is_dir()
    assert any(k == "error" and "notes.txt" in m for k, m in toasts)
    assert any(k == "info" and "Installed Good" in m for k, m in toasts)

    backend.dropZips([QUrl.fromLocalFile(str(old))])
    settle(app, backend, win)
    assert not (wow_root / "_retail_/Interface/AddOns/Old").exists()
    [(path, title, message, key)] = asked
    assert path == str(old) and "Retail" in title and "Forever Beta" in message
    confirm = next(c for c in win.findChildren(QObject) if c.metaObject().className().startswith("Confirm"))
    assert confirm.property("visible") and confirm.property("confirmText") == "Install anyway"

    backend.installZip(path, key, True)  # what Install anyway does
    settle(app, backend, win)
    assert (wow_root / "_retail_/Interface/AddOns/Old").is_dir()


def test_versions_dialog_lists_and_reverts(app, ui, wow_root, tmp_path):
    w = World(wow_root, tmp_path)
    for p in w.m.cfg["providers"]:
        w.m.cfg["providers"][p]["enabled"] = p == "github"
    publish(w, "v1", 1)
    publish(w, "v2", 2)
    w.m.install(w.retail, "github", "o/Foo")
    backend, win = ui(w.m)
    menus = [i for i in _visible(win.contentItem()) if i.objectName() == "rowVersionsMenu"]
    assert len(menus) == 1  # wide rows: Versions… gets a menu of its own

    popup = win.findChild(QObject, "versions")
    click(app, backend, win, menus[0])
    item = next(i for i in _visible(win.contentItem()) if i.objectName() == "versionsItem")
    click(app, backend, win, item)
    assert popup.property("visible")
    info = backend.versionsInfo
    assert [(v["version"], v["installed"], v["latest"]) for v in info["versions"]] == [("v2", True, True), ("v1", False, False)]
    buttons = [i for i in _visible(popup.property("contentItem")) if i.objectName() == "installVersion"]
    assert [b.property("text") for b in buttons] == ["Revert"]
    click(app, backend, win, buttons[0])  # asks first
    confirm = next(c for c in popup.findChildren(QObject) if c.metaObject().className().startswith("Confirm"))
    assert confirm.property("visible") and confirm.property("confirmText") == "Revert"
    assert "pinned" in confirm.property("message")
    QMetaObject.invokeMethod(confirm, "reject")
    settle(app, backend, win)
    assert (w.addons / "Foo/v.lua").read_text() == "v2"

    backend.installVersion("github:o/Foo", "v1", True)
    settle(app, backend, win)
    assert (w.addons / "Foo/v.lua").read_text() == "v1"
    assert [v["version"] for v in backend.versionsInfo["versions"] if v["installed"]] == ["v1"]
    assert backend.addons[0]["pinned"]
    QTest.keyClick(win, Qt.Key_Escape)
    settle(app, backend, win)
    assert not popup.property("visible") and backend.versionsInfo == {}


def test_versions_dialog_explains_no_history(app, ui, wow_root, tmp_path):
    make_addon(wow_root / "_retail_/Interface/AddOns", "Local", toc("Local", "1"))
    backend, win = ui(plain_manager(wow_root, tmp_path))
    backend.loadVersions("local:Local")
    settle(app, backend, win)
    assert "no known source" in backend.versionsInfo["note"]


def test_curseforge_app_import_preview_and_apply(app, ui, wow_root, tmp_path):
    prefix = wow_root.parents[2]
    source = prefix / "drive_c/users/tim/AppData/Roaming" / cfi.RELATIVE
    source.parent.mkdir(parents=True)
    shutil.copy(FIXTURES / "curseforge/AddonGameInstance.json", source)
    make_addon(wow_root / "_retail_/Interface/AddOns", "Pawn", toc("Pawn", "2.14.8"))
    mtime = source.stat().st_mtime_ns
    backend, win = ui(plain_manager(wow_root, tmp_path))

    win.setProperty("pageIndex", 6)
    settle(app, backend, win)
    opener = win.findChild(QQuickItem, "cfImportOpen")
    QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, opener.mapToScene(opener.boundingRect().center()).toPoint())
    settle(app, backend, win)
    popup = win.findChild(QObject, "cfImport")
    assert popup.property("visible")
    res = backend.cfImport
    assert res["dry_run"] and res["counts"]["will track"] == 1 and res["source"] == str(source)
    apply = next(i for i in _visible(popup.property("contentItem")) if i.objectName() == "cfImportApply")
    assert apply.property("enabled") and apply.property("text") == "Import 1"

    backend.applyCurseForgeImport()
    settle(app, backend, win)
    assert backend.cfImport["applied"] == 1
    assert [a["key"] for a in backend.addons] == ["curseforge:4646"]
    assert source.stat().st_mtime_ns == mtime


def test_downloads_folder_setting_is_saved(app, ui, wow_root, tmp_path):
    config.save(plain_manager(wow_root, tmp_path).cfg)
    backend, win = ui(plain_manager(wow_root, tmp_path))
    assert backend.settings["downloadsFolder"] == "" and backend.settings["downloadsDefault"]
    elsewhere = tmp_path / "zips"
    elsewhere.mkdir()
    backend.saveSettings({"autodetect": False, "githubToken": "", "curseforgeKey": "", "wagoKey": "",
                          "backupsKeep": 10, "backupBeforeUpdate": True, "offline": False,
                          "downloadsFolder": str(elsewhere)})
    settle(app, backend, win)
    assert config.load()["downloads"]["folder"] == str(elsewhere)
    assert backend.downloadsFolder == str(elsewhere)
