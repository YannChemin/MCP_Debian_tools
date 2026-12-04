"""Intent-first search over packages, commands, apps and services."""

from __future__ import annotations

import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

from .util import clip_words

STOPWORDS = {
    "a",
    "an",
    "the",
    "to",
    "for",
    "from",
    "with",
    "without",
    "of",
    "in",
    "on",
    "at",
    "by",
    "and",
    "or",
    "how",
    "do",
    "i",
    "can",
    "my",
    "me",
    "is",
    "are",
    "be",
    "use",
    "using",
    "tool",
    "command",
    "package",
    "app",
    "application",
    "debian",
    "linux",
    "best",
    "way",
    "something",
    "that",
    "this",
    "it",
    "as",
    "into",
    "out",
}

KIND_LABEL = {
    "package": "pkg",
    "command": "cmd",
    "app": "app",
    "service": "svc",
    "dbus": "svc",
}
KIND_BONUS = {
    "command": 150,
    "app": 90,
    "package": 30,
    "service": 10,
    "dbus": 5,
}
KIND_ORDER = {"command": 0, "app": 1, "package": 2, "service": 3, "dbus": 4}

# Generic verbs and nouns that match too much on their own.  They are only
# used when no more specific intent matched the query.
WEAK_INTENTS = {
    "extract",
    "text",
    "convert",
    "open",
    "view",
    "file",
    "search",
    "find",
    "system",
    "install",
    "package",
    "document",
    "code",
    "test",
    "debug",
    "monitor",
    "batch",
    "parallel",
    "merge",
    "split",
    "cut",
}


@lru_cache(maxsize=1)
def load_intents() -> dict[str, list[str]]:
    path = Path(__file__).parent / "data" / "intents.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {
        str(key).lower(): [str(value) for value in values]
        for key, values in data.items()
        if isinstance(values, list)
    }


def _matched_intent_values(query: str) -> list[list[str]]:
    raw = query.strip().lower()
    if not raw:
        return []
    normalized = " " + re.sub(r"[^a-z0-9]+", " ", raw) + " "
    matched: list[tuple[str, list[str]]] = []
    for phrase, values in load_intents().items():
        if " " in phrase:
            hit = phrase in normalized
        else:
            hit = bool(re.search(rf"\b{re.escape(phrase)}\b", normalized))
        if hit:
            matched.append((phrase, values))
    strong = [values for phrase, values in matched if phrase not in WEAK_INTENTS]
    if strong:
        return strong
    return [values for _phrase, values in matched]


def query_terms(query: str) -> list[str]:
    raw = query.strip().lower()
    if not raw:
        return []
    words = re.findall(r"[a-z0-9][a-z0-9+.#_-]*", raw)
    filtered = [word for word in words if word not in STOPWORDS]
    if not filtered:
        filtered = words

    expanded = list(filtered)
    for values in _matched_intent_values(query):
        expanded.extend(values)

    seen: set[str] = set()
    out: list[str] = []
    for word in expanded:
        word = word.strip().lower()
        if word and word not in seen:
            seen.add(word)
            out.append(word)
    return out[:24]


def intent_weights(query: str) -> dict[str, int]:
    """Rank curated tools by their position in a matching intent list.

    The first tool in a list is the one we would recommend, so it gets the
    largest bonus.  This keeps canonical answers (``df`` for "disk space")
    above incidental name matches.
    """

    weights: dict[str, int] = {}
    for values in _matched_intent_values(query):
        for index, value in enumerate(values):
            term = value.strip().lower()
            if not term:
                continue
            weight = max(0, 200 - 30 * index)
            if weight > weights.get(term, 0):
                weights[term] = weight
    return weights


def core_terms(query: str) -> list[str]:
    """The user's own words, without intent expansion."""

    words = re.findall(r"[a-z0-9][a-z0-9+.#_-]*", query.strip().lower())
    filtered = [word for word in words if word not in STOPWORDS]
    return filtered or words


def _fts_query(terms: list[str]) -> str:
    parts = []
    for term in terms:
        escaped = term.replace('"', '""')
        if not re.search(r"[a-z0-9]", escaped):
            continue
        # Prefix matching helps partial command names, but turns short words
        # into noise ("trim" -> "trimesh"), so only use it for longer terms.
        suffix = "*" if len(escaped) >= 5 else ""
        parts.append(f'"{escaped}"{suffix}')
    return " OR ".join(parts)


def _fts_rows(
    connection: sqlite3.Connection,
    terms: list[str],
    per_term: int = 40,
) -> list[sqlite3.Row]:
    """Query FTS once per term so no single broad term crowds out the others."""

    found: dict[tuple[str, str, str], sqlite3.Row] = {}
    for term in terms:
        query = _fts_query([term])
        if not query:
            continue
        try:
            rows = connection.execute(
                """
                SELECT kind, name, package, summary, installed,
                       bm25(search_fts, 1.0, 6.0, 3.0, 4.0, 1.0, 2.0) AS rank
                FROM search_fts
                WHERE search_fts MATCH ?
                ORDER BY rank
                LIMIT ?
                """,
                (query, per_term),
            ).fetchall()
        except sqlite3.OperationalError:
            continue
        for row in rows:
            key = (str(row["kind"]), str(row["name"]), str(row["package"]))
            old = found.get(key)
            if old is None or float(row["rank"]) < float(old["rank"]):
                found[key] = row
    return list(found.values())


def _add_hit(
    hits: dict[tuple[str, str, str], dict[str, object]],
    kind: str,
    name: str,
    package: str,
    summary: str,
    installed: int,
    score: float,
) -> None:
    key = (kind, name, package)
    old = hits.get(key)
    item = {
        "kind": kind,
        "name": name,
        "package": package,
        "summary": summary,
        "installed": int(installed),
        "score": score,
    }
    if old is None or item["score"] > old["score"]:
        hits[key] = item


def _exact_hits(connection: sqlite3.Connection, query: str) -> list[dict[str, object]]:
    q = query.strip()
    hits: dict[tuple[str, str, str], dict[str, object]] = {}

    for row in connection.execute(
        "SELECT name, summary, installed FROM packages WHERE name=? COLLATE NOCASE",
        (q,),
    ):
        _add_hit(
            hits,
            "package",
            str(row["name"]),
            str(row["name"]),
            str(row["summary"]),
            int(row["installed"]),
            1200,
        )

    for row in connection.execute(
        """
        SELECT b.name, b.package, b.installed, p.summary
        FROM binaries b LEFT JOIN packages p ON p.name=b.package
        WHERE b.name=? COLLATE NOCASE
        """,
        (q,),
    ):
        _add_hit(
            hits,
            "command",
            str(row["name"]),
            str(row["package"]),
            str(row["summary"] or ""),
            int(row["installed"]),
            1250,
        )

    for row in connection.execute(
        """
        SELECT id, name, package, comment, generic_name, installed
        FROM desktop
        WHERE name=? COLLATE NOCASE OR id=? COLLATE NOCASE
        """,
        (q, q),
    ):
        _add_hit(
            hits,
            "app",
            str(row["name"]),
            str(row["package"]),
            str(row["comment"] or row["generic_name"] or ""),
            int(row["installed"]),
            1150,
        )

    for row in connection.execute(
        "SELECT name, package, description, installed FROM units WHERE name=? COLLATE NOCASE",
        (q,),
    ):
        _add_hit(
            hits,
            "service",
            str(row["name"]),
            str(row["package"]),
            str(row["description"]),
            int(row["installed"]),
            1100,
        )

    for row in connection.execute(
        "SELECT name, package, exec, installed FROM dbus_services WHERE name=? COLLATE NOCASE",
        (q,),
    ):
        _add_hit(
            hits,
            "service",
            str(row["name"]),
            str(row["package"]),
            str(row["exec"]),
            int(row["installed"]),
            1100,
        )

    return list(hits.values())


def search_hits(
    connection: sqlite3.Connection,
    query: str,
    *,
    kind: str = "all",
    installed: str = "any",
    limit: int = 8,
) -> list[dict[str, object]]:
    query = query.strip()
    if not query:
        return []
    kind = kind.strip().lower()
    installed = installed.strip().lower()
    if kind not in {"all", "package", "command", "app", "service"}:
        raise ValueError("kind must be all, package, command, app or service")
    if installed not in {"any", "yes", "no"}:
        raise ValueError("installed must be any, yes or no")
    limit = max(1, min(int(limit or 8), 25))

    terms = query_terms(query)
    core = core_terms(query)
    weights = intent_weights(query)
    qlower = query.lower()
    hits: dict[tuple[str, str, str], dict[str, object]] = {}

    for item in _exact_hits(connection, query):
        _add_hit(
            hits,
            str(item["kind"]),
            str(item["name"]),
            str(item["package"]),
            str(item["summary"]),
            int(item["installed"]),
            float(item["score"]),
        )

    rows = _fts_rows(connection, terms)
    if rows:
        for row in rows:
            item_kind = str(row["kind"])
            name = str(row["name"])
            package = str(row["package"])
            summary = str(row["summary"] or "")
            is_installed = int(row["installed"])
            name_lower = name.lower()
            package_lower = package.lower()
            summary_lower = summary.lower()
            score = -float(row["rank"]) * 10.0
            if name_lower == qlower:
                score += 400
            elif qlower in name_lower:
                score += 150
            if name_lower.startswith(qlower):
                score += 80
            for term in core:
                if term == name_lower:
                    score += 260
                elif term in name_lower:
                    score += 120
                if term in package_lower:
                    score += 25
                if term in summary_lower:
                    score += 45
            for term in terms:
                if term in core:
                    continue
                weight = weights.get(term, 0)
                if term == name_lower:
                    score += 170 + weight
                elif term in name_lower:
                    score += 35 + weight // 5
            if is_installed:
                score += 60
            score += KIND_BONUS.get(item_kind, 0)
            _add_hit(
                hits,
                item_kind,
                name,
                package,
                summary,
                is_installed,
                score,
            )

    result = []
    for item in hits.values():
        item_kind = str(item["kind"])
        if kind != "all":
            if kind == "service":
                if item_kind not in {"service", "dbus"}:
                    continue
            elif item_kind != kind:
                continue
        if installed == "yes" and not int(item["installed"]):
            continue
        if installed == "no" and int(item["installed"]):
            continue
        result.append(item)

    result.sort(
        key=lambda item: (
            -float(item["score"]),
            KIND_ORDER.get(str(item["kind"]), 9),
            str(item["name"]).lower(),
        )
    )
    return result[:limit]


def format_hits(hits: list[dict[str, object]], query: str) -> str:
    if not hits:
        return (
            f'No match for "{query}".\n'
            'Try a broader intent (e.g. "pdf text", "video trim", "disk usage"), '
            "or deb_provides(\"<command>\") to locate a package by command."
        )

    lines: list[str] = []
    for item in hits:
        kind = str(item["kind"])
        label = KIND_LABEL.get(kind, kind)
        status = "installed" if int(item["installed"]) else "available"
        name = str(item["name"])
        package = str(item["package"])
        summary = clip_words(str(item["summary"] or ""), 110)
        if kind == "package":
            prefix = f"{name} ({label}, {status})"
        elif package and package != name:
            prefix = f"{name} ({label}, {status}) {package}"
        else:
            prefix = f"{name} ({label}, {status})"
        lines.append(f"{prefix} — {summary}" if summary else prefix)

    top = hits[0]
    top_name = str(top["name"])
    if str(top["kind"]) == "command":
        lines.append(
            f'hint: deb_card("{top_name}") for usage; '
            f'deb_man("{top_name}", mode="examples") for copyable invocations.'
        )
    elif str(top["kind"]) == "package":
        lines.append(
            f'hint: deb_card("{top_name}") for binaries and man pages; '
            "deb_install_plan(package) if it is not installed."
        )
    else:
        lines.append(f'hint: deb_card("{top_name}") for details.')
    return "\n".join(lines)
