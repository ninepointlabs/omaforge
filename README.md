<p align="center">
  <img src="omaforge/ui/icons/omaforge.svg" width="96" alt="">
</p>

<h1 align="center">omaforge</h1>

<p align="center">
  A World of Warcraft addon manager for <a href="https://omarchy.org">Omarchy</a>.<br>
  Retail, Classic, Forever and every PTR and beta, running under Wine or Proton.<br>
  <a href="https://omaforge.myazerothlife.com">omaforge.myazerothlife.com</a>
</p>

<p align="center">
  <a href="https://github.com/ninepointlabs/omaforge/releases/latest"><img src="https://img.shields.io/github/v/release/ninepointlabs/omaforge?label=release" alt="Latest release"></a>
  <a href="https://github.com/ninepointlabs/omaforge/actions/workflows/ci.yml"><img src="https://github.com/ninepointlabs/omaforge/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/ninepointlabs/omaforge" alt="MIT license"></a>
</p>

![Installed addons for Retail, with two updates waiting](docs/screenshots/installed.png)

omaforge finds every WoW client in your Wine prefixes and shows what each one
has installed, including addons it did not install itself. It installs and
updates addons from CurseForge, WoWInterface and GitHub. It follows your
Omarchy theme and includes a command line for timers and keybindings.

## Contents

- [Features](#features)
- [Install](#install)
- [Using it](#using-it)
- [Command line](#command-line)
- [Addon sources](#addon-sources)
- [Game versions](#game-versions)
- [Files](#files)
- [Development](#development)

## Features

**Every client, found for you.** omaforge scans Lutris, Steam/Proton, Bottles,
Heroic and `~/.wine` prefixes, plus any folder you add, for
`World of Warcraft`. It lists every client folder inside: Retail, PTR, xPTR,
beta, Classic Era, progression Classic, anniversary realms and
**World of Warcraft: Forever**. Each client is a separate entry in the sidebar.

**Knows what you already have.** Copies you installed by hand or with another
manager are recognized:

- CurseForge folder fingerprints identify the exact file you have.
- TOC headers (`X-Curse-Project-ID`, `X-WoWI-ID`, `X-Wago-ID`) link addons to their sources.
- WoWInterface folder lists and GitHub links in the TOC catch the rest.
- Addons spread over many folders (DBM, BigWigs, ElvUI, WeakAuras) show as one
  entry, and uninstalling removes every folder.
- Anything omaforge can't place is listed as *unknown*, never hidden.

**Finds the good stuff.** Explore ranks the top addons for the selected game,
with icons, download counts and categories.

![Explore: the most popular Retail addons on CurseForge](docs/screenshots/explore.png)

- **CurseForge:** rank by popularity, total downloads or recent updates, and
  filter by category.
- **WoWInterface:** rank by downloads this month, total downloads, favorites or
  recent updates.

Each game version gets its own list, so Forever shows Forever addons:

![Explore: the most favorited Forever addons on WoWInterface](docs/screenshots/explore-forever.png)

Neither site publishes star ratings. CurseForge's popularity rank and
WoWInterface's favorites are the closest signals, so those are what omaforge
shows.

**Search across sources** and sort the results by downloads, popularity,
favorites, recent updates or name. An addon whose name matches your search
exactly comes first, whichever source it is on. Paste a GitHub URL to install
straight from a repository's releases.

**Search by author.** Type `author:name` (or `author:"two words"`) to list
everything that author has made, or click the author's name on any result.
Other words in the search narrow the list. A search that is exactly an
author's name also shows that author's addons. On GitHub this finds the
user's or organization's repositories tagged `wow-addon`.

![Search for author:Stanzilla: WeakAuras and the rest of their addons, with the author link under the pointer](docs/screenshots/search.png)

**See before you install.** Click any addon for its full description,
screenshots and links from its source. Click a screenshot to see it full
size; <kbd>Esc</kbd> or a click outside closes the window.

![Details for Deadly Boss Mods: description, screenshots and links](docs/screenshots/details.png)

**Updates without surprises.**

- **Safe updates:** each download is unpacked next to `AddOns`, then swapped
  in with atomic renames. If anything fails, the previous version is put back.
  Folders a new version no longer ships are removed.
- **Your control:** pin an addon to keep its version, ignore it, or follow its
  stable, beta or alpha channel.
- **Version history and rollback:** *Versions…* in an addon's <kbd>⋯</kbd> menu
  lists its CurseForge or GitHub releases, newest first, with dates and
  channels. Install any of them; going back to an older one pins the addon so
  *Update all* doesn't undo it. Files a CurseForge author only offers on
  curseforge.com are marked and can't be installed. WoWInterface keeps only an
  addon's latest release, so those addons have no history.
- **Settings are protected:** `WTF` (SavedVariables, keybindings, client
  settings) is backed up before every bulk update, and any backup can be
  restored from the Backups tab.

![WTF backups with restore](docs/screenshots/backups.png)

**Zips you downloaded yourself.** The Downloads tab lists the addon zips in
your downloads folder (the XDG download folder, or one you choose in Settings),
with a count of the ones not yet installed on the tab. Each row shows the
addon, the zip's version against the installed one, and the game versions its
TOC is for. **Install to …** puts it in with the same safe swap as an update,
and you can also drop a zip anywhere on the window. A zip built for another
game version asks first. Zips that aren't addons, are damaged, or hold unsafe
paths or symlinks are skipped. The zip itself is never moved, renamed or
deleted.

**Moving from the CurseForge app.** *Settings → Import from CurseForge app…*
reads the app's list of the addons it installed (`AddonGameInstance.json`,
natively or inside a Wine prefix), matches each one to its folders, and shows
what it would track, client by client, before anything changes. Importing only
records those addons as CurseForge addons so omaforge can update them: nothing
is downloaded or installed, pins and ignores stay as they are, and the app's
file is only read.

**Looks like Omarchy.** omaforge uses the active Omarchy theme's colors and
font, and re-themes live when you run `omarchy theme set`. On other desktops it
uses a built-in dark theme.

![omaforge in Tokyo Night, Catppuccin Latte, Gruvbox and Rosé Pine](docs/screenshots/themes.png)

**Moves with you.** Export a client's addon list to JSON and import it on
another machine or into another client.

## Install

omaforge is built for Omarchy but runs on any Linux desktop. Packages are
attached to every
[release](https://github.com/ninepointlabs/omaforge/releases/latest).

### Omarchy and Arch

```sh
sudo pacman -U omaforge-*-any.pkg.tar.zst
omaforge setup omarchy                                 # "WoW Addons" in the Omarchy menu
omaforge setup omarchy --keybind "SUPER + SHIFT + Z"   # optional keybinding
```

omaforge also appears in the app launcher as **Omaforge**.
`omaforge setup omarchy --remove` removes the menu entry and keybinding. Both
are kept between marker comments in
`~/.config/omarchy/extensions/omarchy-menu.jsonc` and
`~/.config/hypr/bindings.lua`, and a backup is written first.

### Debian, Ubuntu and Fedora

On Debian 13 or newer and Ubuntu 26.04 or newer:

```sh
sudo apt install ./omaforge_*_all.deb
```

On Fedora:

```sh
sudo dnf install ./omaforge-*.noarch.rpm
```

omaforge appears in the app launcher as **Omaforge**. Outside Omarchy it uses
its own theme, light or dark to match your desktop, and your system's monospace
font.

### With autonomix-cli

[autonomix-cli](https://github.com/ninepointlabs/autonomix-cli) installs the
right package for your distribution from the latest release and keeps it
updated:

```sh
autonomix-cli add https://github.com/ninepointlabs/omaforge
```

### Any other Linux (AppImage)

Each release also has an AppImage, `omaforge-<version>-x86_64.AppImage`, with
its own Python and Qt inside, so nothing else needs installing. It runs on any
x86_64 Linux with glibc 2.34 or newer (Ubuntu 22.04, Debian 12, Fedora 39,
openSUSE Leap 15.6, RHEL 9 and newer), and includes the CurseForge key like
the packages do.

```sh
chmod +x omaforge-*-x86_64.AppImage
./omaforge-*-x86_64.AppImage                 # the window
./omaforge-*-x86_64.AppImage update          # the command line works the same way
```

To get it in your app menu and dock, let [Gear Lever](https://flathub.org/apps/it.mijorus.gearlever)
or [AppImageLauncher](https://github.com/TheAssassin/AppImageLauncher) take it
in: they use the menu entry and icons inside, and can update it in place when
a new release comes out. Without one of those, the AppImage can do it itself:

```sh
./omaforge-*-x86_64.AppImage --install-desktop-entry   # menu entry and icons, in ~/.local/share
./omaforge-*-x86_64.AppImage --remove-desktop-entry    # undo it
```

The entry points at wherever the AppImage is now, so run it again if you move
the file. The AppImage doesn't install the daily update timer, and
`omaforge setup omarchy` is for the Arch package; on Omarchy, use that.

The AppImage mounts itself with FUSE. Its runtime carries its own FUSE
library, so the old advice to install `libfuse2` does not apply; it only needs
the `fusermount3` (or `fusermount`) helper that desktops ship. If it will not
start with a message about FUSE, install `fuse3`, or run it with
`--appimage-extract-and-run`.

### Anywhere else

Any distribution with Python 3.11 or newer, including Ubuntu 24.04, can
install omaforge with [pipx](https://pipx.pypa.io). PySide6 then comes from
PyPI:

```sh
pipx install "omaforge[gui] @ git+https://github.com/ninepointlabs/omaforge"
```

A pipx install has no app launcher entry or update timer, and no built-in
CurseForge key (see below).

### CurseForge key and daily updates

Release packages include omaforge's CurseForge API key, so CurseForge works out
of the box. A package built from source (`cd packaging && makepkg -si`, the AUR, or
pipx) doesn't include it. Add your own key under **Settings**, or in
`~/.config/omaforge/config.toml`:

```toml
[providers.curseforge]
api_key = "..."
```

For daily updates with a desktop notification:

```sh
systemctl --user enable --now omaforge-update.timer
```

## Using it

| Key | Action |
|---|---|
| <kbd>Ctrl</kbd>+<kbd>R</kbd> | check for updates |
| <kbd>Ctrl</kbd>+<kbd>U</kbd> | update everything that isn't pinned or ignored |
| <kbd>Ctrl</kbd>+<kbd>1</kbd>…<kbd>6</kbd> | Installed, Explore, Search, Starred, Backups, Downloads |
| <kbd>Ctrl</kbd>+<kbd>K</kbd> | search |
| <kbd>Ctrl</kbd>+<kbd>F</kbd> | filter installed addons |
| <kbd>Ctrl</kbd>+<kbd>,</kbd> | settings |
| <kbd>Alt</kbd>+<kbd>↑</kbd> <kbd>Alt</kbd>+<kbd>↓</kbd> | previous or next game version in the sidebar |
| <kbd>Ctrl</kbd>+<kbd>Q</kbd> | quit |
| <kbd>F1</kbd> | about omaforge |
| <kbd>Esc</kbd> | close an addon's details or screenshot |

Click an addon anywhere outside its buttons to see its description,
screenshots and links from its source. Click a screenshot to see it full size
and use <kbd>←</kbd> <kbd>→</kbd> to browse. <kbd>Esc</kbd> or a click outside
closes either view.

Click the <kbd>☆</kbd> on an addon to come back to it later, installed or not.
The Starred tab lists every star, and Install there puts the addon into the game
version selected in the sidebar. Stars are shared by all your game versions, and
stay when you remove the addon. An addon with no known source can't be starred.

Hover over an addon's folder count to see its folders, and over a client in
the sidebar to see where it lives.

The window works down to 640 pixels wide, so it can be tiled beside another
one. In a narrow window each addon's channel, Pin, Ignore and Remove move into
its <kbd>⋯</kbd> menu (where *Versions…* always is), and Import and Export into
the toolbar's.

Drop an addon zip on the window to install it into the game version selected
in the sidebar.

**About** (at the bottom of the sidebar, in Settings, or <kbd>F1</kbd>) shows
the version, license, Nine Point Labs and the support address,
[help@ninepointlabs.com](mailto:help@ninepointlabs.com).

## Command line

Everything the app does is also available as a command:

```sh
omaforge                          # open the app
omaforge clients                  # detected clients
omaforge list --check -c forever  # installed addons and available updates
omaforge update --all --notify    # update every client; WTF is backed up first
omaforge explore -c forever       # top 25 Forever addons on CurseForge
omaforge explore -p wowi --sort favorites -n 50
omaforge search weakauras --sort downloads
omaforge search -c forever --author ninepointlabs   # or: search author:ninepointlabs
omaforge install curseforge:2382 github:DeadlyBossMods/DeadlyBossMods wowi:11190
omaforge pin|unpin|ignore|unignore <addon>
omaforge channel <addon> beta
omaforge uninstall <addon>        # asks first for unknown addons; --yes skips
omaforge backup [create|list|restore <id>]
omaforge export retail.json && omaforge import retail.json -c forever
omaforge downloads                # addon zips in the downloads folder
omaforge install-zip ~/Downloads/Foo-1.2.zip [--force]
omaforge import-curseforge --dry-run   # what the CurseForge app tracks; then without --dry-run
omaforge versions <addon>         # releases, newest first
omaforge install-version <addon> <release-id|version> [--no-pin]
omaforge setup omarchy [--keybind KEYS] [--remove]
```

- Addons can be named by key, folder or title.
- `-c` picks a client by game (`retail`, `forever`), folder (`classic_beta`) or key.
- Every command takes `--json` for scripts and `--offline` to use cached data only.
- `search --author NAME` (or `author:NAME` in the query) lists that author's
  addons on every source: CurseForge and WoWInterface by the author field, GitHub
  by the owner's repositories tagged `wow-addon`. Other words narrow the list.
- `install-zip` takes a path or a file name from `omaforge downloads`. `--force`
  installs a zip built for another game version and takes over folders another
  addon owns.
- `install-version` pins the addon when the release isn't the latest
  (`--no-pin` doesn't) and backs up `WTF` first when backups before updates are
  on (`--no-backup` skips it). With `--offline`, `versions` uses cached release
  lists only.
- `import-curseforge` looks for the CurseForge app's list itself; `--file`
  gives it by hand. It never downloads anything, so it works offline.

## Addon sources

| Source | Needs | Notes |
|---|---|---|
| CurseForge | API key (included in release builds) | Search, top lists, install, update, fingerprint matching. See below for addons whose authors disable downloads in other apps. |
| WoWInterface | nothing | Public MMOUI API. One release per addon. |
| GitHub | nothing (token optional) | Releases built with the BigWigs packager; `release.json` picks the right zip for each game. A token raises the rate limit from 60 to 5,000 requests an hour. |
| Wago Addons | - | Not supported yet; support is coming. No key is needed until then. |

About half of the most popular CurseForge addons have downloads in other apps
turned off by their authors. For those, omaforge looks for the same addon on
GitHub (using the source link on its CurseForge page) or on WoWInterface. If
it finds one, it installs from there and keeps updating from that source.
Otherwise it says so, and **Page** opens the addon on curseforge.com.

omaforge never scrapes websites and never uses another app's API keys.

## Game versions

Clients are identified from their files: `.flavor.info` gives the product
(`wow`, `wow_classic_era`, `wow_classic_beta`, …), and `.build.info` gives its
version. One table, [`omaforge/core/flavors.toml`](omaforge/core/flavors.toml),
maps these to a game, the TOC suffixes that game reads, and the release flavors
to install. To add a branch without a code change, put rules in
`~/.config/omaforge/flavors.toml`; they are tried before the built-in ones.

**World of Warcraft: Forever**

- The release client is `_forever_`, product `wowf`. Battle.net can install
  it before launch; until the game has been run it has no `Interface/AddOns`
  folder, and its version may be blank in `.build.info`. omaforge lists it
  anyway (`not installed yet`) and creates `Interface/AddOns` on the first
  addon install.
- The beta client is `_classic_beta_`, product `wow_classic_beta`, version
  1.60.x (interface 16001). With both installed, `-c forever` picks the
  release client and `-c classic_beta` the beta. A leftover `_classic_beta_`
  whose version Battle.net no longer lists is still shown as Forever Beta,
  by an unverified rule.
- The BigWigs packager builds for it as flavor `forever` (alias `camelot`),
  with `_Camelot` TOC files.
- CurseForge lists it as game version type 88568.
- Whether the client also reads `_Classic` TOCs hasn't been confirmed.
- Any other client in the 1.60 range (a future PTR, say) is treated as
  Forever by an unverified rule.
- WoWInterface can't tell Forever and Classic Era addons apart, so its Forever
  lists include Classic Era addons.

## Files

| Path | What |
|---|---|
| `~/.config/omaforge/config.toml` | settings and API keys (mode 0600) |
| `~/.config/omaforge/flavors.toml` | optional extra flavor rules |
| `~/.local/share/omaforge/state.json` | what omaforge installed; pins, ignores, channels, stars |
| `~/.local/share/omaforge/backups/` | WTF snapshots per client |
| `~/.cache/omaforge/` | cached API responses |
| `~/.config/CurseForge/agent/GameInstances/AddonGameInstance.json` | the CurseForge app's list (also looked for under `AppData/Roaming` in Wine prefixes); read only by *Import from CurseForge app* and never written |

If `config.toml` or `flavors.toml` can't be read, every command stops with the
file name and what is wrong, and the app shows the same message with Save
turned off, so the file is never written over. The app can set the file aside
(it is kept as `config.toml.broken-<time>`) and start from the defaults.
`state.json` is written by omaforge itself, so a damaged one is moved to
`state.json.damaged-<time>` and a new one started; omaforge says so, and you
can restore the old one by hand.

## Development

```sh
uv venv --system-site-packages --python /usr/bin/python3 .venv
uv pip install --python .venv/bin/python pytest
.venv/bin/python -m pytest -q
.venv/bin/python -m omaforge
```

- **Structure:** the core (`omaforge/core`) has no Qt dependency. The UI
  (`omaforge/ui`) is PySide6 + Qt Quick and talks to the core only through
  `Manager`.
- **Screenshots:** `tools/screenshots.py` regenerates the images in
  `docs/screenshots` from the real UI, offscreen. Point it at a demo install,
  not your own, because paths show up in the UI.

### Releasing

1. Bump `pkgver` in `packaging/PKGBUILD` and `version` in `pyproject.toml` and
   `omaforge/__init__.py`.
2. Push a `v<version>` tag.

The Release workflow then:

- builds the Arch package in an Arch container, with the CurseForge key from
  the `CURSEFORGE_API_KEY` repository secret embedded (obfuscated; see
  `omaforge/buildkey.py`),
- runs the tests,
- builds the `.deb` and `.rpm` from the same wheel with
  [nfpm](https://nfpm.goreleaser.com) (`packaging/nfpm.yaml`),
- installs each package on Arch, Debian 13, Ubuntu 26.04 and Fedora and loads
  the UI from it,
- attaches all three packages to a GitHub release,
- then builds the AppImage on Ubuntu 22.04 (`.github/workflows/appimage.yml`,
  same key), checks it with `packaging/appimage/smoke.sh`, and attaches it with
  its `.zsync` and `.sha256`, adding a line to the release notes.

The key is never committed. To build and check the AppImage locally (in
Docker, without the key):

```sh
scripts/build-appimage.sh --test
```

## License

MIT
