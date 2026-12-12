"""Search queries: the `author:` prefix and the exact-name ranking shared by every provider."""

import re

from omaforge.core.models import RemoteAddon

# author:name or author:"two words", anywhere in the query.
AUTHOR = re.compile(r"""(?:^|\s)author:(?:"([^"]*)"|(\S+))""", re.I)


def norm(text: str) -> str:
    """'Forever-Rogue' and 'forever rogue' compare equal."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def parse_query(query: str) -> tuple[str, str | None]:
    """('rest of the query', author or None) from 'author:ninepointlabs rest of the query'."""
    m = AUTHOR.search(query)
    if not m:
        return query.strip(), None
    author = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    rest = (query[: m.start()] + " " + query[m.end():]).strip()
    return re.sub(r"\s+", " ", rest), author or None


def author_query(author: str) -> str:
    """The query text that searches for this author, quoted when it has spaces."""
    return f'author:"{author}"' if re.search(r"\s", author) else f"author:{author}"


def authors(addon: RemoteAddon) -> list[str]:
    """CurseForge lists several authors as 'a, b'."""
    return [a.strip() for a in addon.author.split(",") if a.strip()]


def by_author(addon: RemoteAddon, author: str) -> bool:
    return author.strip().lower() in (a.lower() for a in authors(addon))


def exact_name(addon: RemoteAddon, text: str) -> bool:
    """The query is the addon's name (CurseForge/WoWInterface title, GitHub repo name)."""
    q = norm(text)
    if not q:
        return False
    names = {norm(addon.name)}
    if addon.provider == "github":
        names.add(norm(addon.id.rsplit("/", 1)[-1]))
    return q in names


def matches_text(addon: RemoteAddon, text: str) -> bool:
    """Every word of the query appears in the name, summary or folders (filters an author's addons)."""
    hay = norm(" ".join([addon.name, addon.id, addon.summary, *addon.folders]))
    return all(t in hay for t in norm(text).split())


def rank(results: list[RemoteAddon], text: str, author: str | None = None) -> list[RemoteAddon]:
    """Exact name matches first, then addons by `author`, then the rest, each in the order given."""

    def tier(a: RemoteAddon) -> int:
        if exact_name(a, text):
            return 0
        if author and by_author(a, author):
            return 1
        return 2

    return sorted(results, key=tier)


def dedupe(results: list[RemoteAddon]) -> list[RemoteAddon]:
    seen, out = set(), []
    for r in results:
        if (r.provider, r.id) not in seen:
            seen.add((r.provider, r.id))
            out.append(r)
    return out
