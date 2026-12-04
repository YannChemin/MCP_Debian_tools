"""Fetch and turn man pages into small, focused excerpts."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from .db import connect
from .util import clean_text, clip, clip_words, collapse_ws, now_iso, run, truncate

HEADER_RE = re.compile(r"^[A-Z][A-Z0-9 _/-]{1,40}$")
OPTION_RE = re.compile(
    r"^\s{0,12}(-{1,2}[A-Za-z0-9?][^\s,;]*(?:\s*,\s*-{1,2}[A-Za-z0-9?][^\s,;]*)?)\s*(.*)$"
)
TLDR_CODE_RE = re.compile(r"`([^`]+)`")

SECTION_ORDER = {"1": 0, "8": 1, "6": 2, "5": 3, "7": 4, "4": 5, "3": 6, "2": 7, "9": 8}


def _resolve_manpage(
    name: str,
    section: str | None,
    connection: sqlite3.Connection | None,
) -> tuple[str, str] | None:
    if connection is None:
        return None
    if section:
        row = connection.execute(
            "SELECT path, section FROM manpages WHERE name=? COLLATE NOCASE AND section=? LIMIT 1",
            (name, section),
        ).fetchone()
    else:
        row = connection.execute(
            """
            SELECT path, section FROM manpages
            WHERE name=? COLLATE NOCASE
            ORDER BY CASE section
                WHEN '1' THEN 0 WHEN '8' THEN 1 WHEN '6' THEN 2
                WHEN '5' THEN 3 WHEN '7' THEN 4 WHEN '4' THEN 5
                WHEN '3' THEN 6 WHEN '2' THEN 7 WHEN '9' THEN 8
                ELSE 9 END
            LIMIT 1
            """,
            (name,),
        ).fetchone()
    if row is None:
        return None
    return str(row["path"]), str(row["section"])


def man_text(
    name: str,
    section: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> str | None:
    """Return cleaned man-page text, using a small on-disk cache."""

    name = name.strip()
    if not name or name.startswith("-"):
        return None

    resolved = _resolve_manpage(name, section, connection)
    path: str | None = None
    resolved_section = section
    if resolved and Path(resolved[0]).exists():
        path, resolved_section = resolved

    if path:
        try:
            mtime = int(Path(path).stat().st_mtime)
        except OSError:
            mtime = 0
        cache_key = f"path:{path}:{mtime}"
    else:
        cache_key = f"name:{name}:{resolved_section or ''}"

    if connection is not None:
        try:
            row = connection.execute(
                "SELECT text FROM man_cache WHERE key=?", (cache_key,)
            ).fetchone()
            if row:
                return str(row["text"])
        except sqlite3.Error:
            pass

    args = ["man", "-P", "cat"]
    if path:
        args.append(path)
    elif resolved_section:
        args.extend([resolved_section, name])
    else:
        args.append(name)

    result = run(args, timeout=8, env={"MANWIDTH": "100"})
    if result.returncode != 0 or not result.stdout.strip():
        return None

    text = clean_text(result.stdout)
    if not text.strip():
        return None

    if connection is not None:
        try:
            connection.execute(
                "INSERT OR REPLACE INTO man_cache(key, text, fetched_at) VALUES (?, ?, ?)",
                (cache_key, text, now_iso()),
            )
            connection.commit()
        except sqlite3.Error:
            pass
    return text


def parse_sections(text: str) -> dict[str, str]:
    """Split a rendered man page into its all-caps sections."""

    sections: dict[str, list[str]] = {}
    current: str | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if (
            current is not None or not sections
        ) and stripped and not line.startswith(" ") and HEADER_RE.fullmatch(stripped):
            current = stripped
            sections.setdefault(current, [])
            continue
        if current is not None:
            sections[current].append(line)

    if not sections:
        return {"DESCRIPTION": text.strip()}

    normalized: dict[str, str] = {}
    for key, lines in sections.items():
        body = "\n".join(lines).strip()
        body = re.sub(r"\n{3,}", "\n\n", body)
        normalized[key] = body
    return normalized


def synopsis(
    text_or_sections: str | dict[str, str],
) -> tuple[str, str]:
    """Return the NAME line and the SYNOPSIS block."""

    sections = (
        parse_sections(text_or_sections)
        if isinstance(text_or_sections, str)
        else text_or_sections
    )
    name = collapse_ws(sections.get("NAME", ""))
    syn = sections.get("SYNOPSIS", "").strip()
    if syn:
        lines = [line.strip() for line in syn.splitlines() if line.strip()]
        syn = "\n".join(lines)
    else:
        syn = name
    return name, clip(syn, 800)


def _looks_like_command(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if stripped.startswith(("$ ", "# ")):
        return True
    return bool(re.match(r"^[A-Za-z0-9_./+-]+(?:\s+[^\s]+)?", stripped))


def examples(text: str, limit: int = 5, max_chars: int = 1400) -> str:
    """Extract EXAMPLES blocks, with a small fallback for `$ command` lines."""

    sections = parse_sections(text)
    raw = sections.get("EXAMPLES") or sections.get("EXAMPLE") or ""
    if not raw:
        description = sections.get("DESCRIPTION", "")
        command_lines = [
            line
            for line in description.splitlines()
            if line.strip().startswith(("$ ", "# "))
        ]
        raw = "\n".join(command_lines)

    if not raw:
        return ""

    blocks: list[list[str]] = []
    current: list[str] = []
    for line in raw.splitlines():
        if line.strip():
            current.append(line.rstrip())
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)

    selected: list[str] = []
    for block in blocks:
        cleaned = [line.strip() for line in block if line.strip()]
        if not cleaned:
            continue
        # Keep the block if it contains a command-looking line.  Man examples
        # often have a short prose lead-in followed by an indented command.
        if any(_looks_like_command(line) for line in cleaned):
            selected.append("\n".join(cleaned))
        if len(selected) >= limit:
            break

    if not selected:
        selected = [
            "\n".join(line.strip() for line in block if line.strip())
            for block in blocks[:limit]
        ]

    return truncate("\n\n".join(selected), max_chars)


def tldr_examples(name: str, max_chars: int = 900) -> str:
    """Optional: use tldr if the user has it installed."""

    result = run(["tldr", "--markdown", name], timeout=3)
    if result.returncode != 0:
        return ""
    commands: list[str] = []
    for line in result.stdout.splitlines():
        match = TLDR_CODE_RE.search(line)
        if match:
            code = match.group(1).strip()
            if code and not code.startswith(("http://", "https://")):
                commands.append(f"$ {code}")
        if len(commands) >= 5:
            break
    return truncate("\n".join(commands), max_chars)


def options(
    text: str,
    query: str = "",
    limit: int = 20,
) -> list[dict[str, str]]:
    """Parse the OPTIONS section into compact option/description pairs."""

    sections = parse_sections(text)
    # Prefer a dedicated list section (curl: "ALL OPTIONS") and fall back to
    # OPTIONS.  Merging both would drag in prose that merely starts with "--".
    variant = next(
        (
            body
            for key, body in sections.items()
            if key != "OPTIONS" and key.endswith("OPTIONS")
        ),
        "",
    )
    raw = variant or sections.get("OPTIONS", "")
    if not raw:
        return []

    items: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in raw.splitlines():
        match = OPTION_RE.match(line)
        if match:
            token = match.group(1).strip()
            desc = match.group(2).strip()
            if token not in {"-", "--"}:
                if current:
                    items.append(current)
                current = {"opt": token, "desc": desc}
                continue
        if current is not None:
            extra = line.strip()
            if extra:
                current["desc"] = (current["desc"] + " " + extra).strip()

    if current:
        items.append(current)

    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        token = item["opt"].strip()
        if not token or token in seen:
            continue
        # A real option token is short and punctuation-free; this drops prose
        # that happens to start with "--".  A comma is allowed for "-s, --long".
        if len(token) > 40 or any(char in token for char in ".()"):
            continue
        seen.add(token)
        normalized.append(
            {
                "opt": token,
                "desc": collapse_ws(item["desc"]).strip(),
            }
        )

    if query.strip():
        terms = [term.lower() for term in re.findall(r"[A-Za-z0-9]+", query)]
        if terms:
            matching = [
                (item, sum(term in item["opt"].lower() for term in terms))
                for item in normalized
            ]
            matching = [
                (item, hits)
                for item, hits in matching
                if hits
                or any(
                    term in (item["opt"] + " " + item["desc"]).lower()
                    for term in terms
                )
            ]

            def rank(pair: tuple[dict[str, str], int]) -> tuple[int, int]:
                item, hits = pair
                names = [
                    part.split()[0].rstrip(",").lower()
                    for part in item["opt"].split(",")
                ]
                long_names = [
                    name.lstrip("-") for name in names if name.startswith("--")
                ] or [names[0].lstrip("-")]
                if any(term in long_names for term in terms):
                    closeness = 0
                elif any(name.startswith(term) for name in long_names for term in terms):
                    closeness = 1
                else:
                    closeness = 2
                return (-hits, closeness)

            matching.sort(key=rank)
            normalized = [item for item, _ in matching]

    return normalized[:limit]


def format_options_compact(
    items: list[dict[str, str]],
    max_items: int = 6,
    max_words: int = 7,
) -> str:
    parts: list[str] = []
    for item in items[:max_items]:
        desc_words = item["desc"].split()
        desc = " ".join(desc_words[:max_words])
        if len(desc_words) > max_words:
            desc += "…"
        if desc:
            parts.append(f"{item['opt']} {desc}".strip())
        else:
            parts.append(item["opt"])
    return ", ".join(parts)


def files_env(text: str, max_chars: int = 1600) -> str:
    sections = parse_sections(text)
    parts: list[str] = []
    for key in ("FILES", "ENVIRONMENT"):
        if sections.get(key):
            parts.append(f"{key}:\n{sections[key]}")
    return truncate("\n\n".join(parts), max_chars)


def excerpt(
    name: str,
    mode: str = "synopsis",
    query: str = "",
    max_chars: int = 6000,
    section: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> str:
    """Return a focused man-page excerpt for the MCP/CLI."""

    valid = {"synopsis", "examples", "options", "files", "full"}
    if mode not in valid:
        return f"error: mode must be one of {', '.join(sorted(valid))}"

    own_connection = False
    if connection is None:
        connection = connect()
        own_connection = True
    try:
        text = man_text(name, section=section, connection=connection)
        if not text:
            return f"(no man page found for '{name}')"

        sections = parse_sections(text)
        if mode == "synopsis":
            name_line, syn = synopsis(sections)
            parts = [part for part in (name_line, syn) if part]
            return truncate("\n".join(parts), max_chars)
        if mode == "examples":
            body = examples(text)
            if not body:
                body = tldr_examples(name)
            if not body:
                _, syn = synopsis(sections)
                if syn:
                    return truncate(
                        "SYNOPSIS (the page has no EXAMPLES section):\n"
                        + syn
                        + "\nTry mode=options for flags.",
                        max_chars,
                    )
                return "No EXAMPLES section found. Try mode=options or mode=full."
            return truncate(body, max_chars)
        if mode == "options":
            items = options(text, query=query)
            if not items:
                if query:
                    return f"No options matched '{query}'. Try mode=full."
                return "No OPTIONS section found. Try mode=full."
            lines = [
                f"{item['opt']}  {clip_words(collapse_ws(item['desc']), 170)}"
                for item in items
            ]
            return truncate("\n".join(lines), max_chars)
        if mode == "files":
            body = files_env(text)
            return truncate(body or "No FILES/ENVIRONMENT section found.", max_chars)
        return truncate(text, max_chars)
    finally:
        if own_connection:
            connection.close()
