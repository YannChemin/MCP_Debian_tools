"""High-level operations shared by the MCP server and the CLI.

Every public function here is read-only unless it is named ``refresh``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from . import __version__, config
from .cards import card_for, compare_cards
from .db import connect, get_meta
from .index import ensure_index, index_is_stale
from .install import format_install_plan, install_plan
from .man import excerpt
from .provides import provides_text
from .search import format_hits, search_hits
from .sources import helper_states
from .util import human_size, truncate


def open_index(force: bool = False, scope: str = "all") -> sqlite3.Connection:
    """Ensure the index exists and return a read connection to it."""

    path = ensure_index(force=force, scope=scope)
    return connect(path, readonly=True)


def search(
    query: str,
    kind: str = "all",
    installed: str = "any",
    limit: int = 8,
) -> str:
    connection = open_index()
    try:
        hits = search_hits(
            connection, query, kind=kind, installed=installed, limit=limit
        )
    finally:
        connection.close()
    text = format_hits(hits, query)
    return truncate(text, config.max_output())


def card(target: str, kind: str = "auto") -> str:
    connection = open_index()
    try:
        text = card_for(connection, target, kind=kind)
    finally:
        connection.close()
    return truncate(text, config.max_output())


def man(
    name: str,
    mode: str = "synopsis",
    query: str = "",
    section: str | None = None,
    max_chars: int | None = None,
) -> str:
    connection = open_index()
    try:
        text = excerpt(
            name,
            mode=mode,
            query=query,
            max_chars=max_chars or config.max_output(),
            section=section,
            connection=connection,
        )
    finally:
        connection.close()
    return truncate(text, config.max_output())


def provides(target: str) -> str:
    connection = open_index()
    try:
        text = provides_text(connection, target)
    finally:
        connection.close()
    return truncate(text, config.max_output())


def plan(package: str, recommends: bool = True) -> str:
    connection = open_index()
    try:
        result = install_plan(connection, package, recommends=recommends)
    finally:
        connection.close()
    return truncate(format_install_plan(result), config.max_output())


def compare(targets: list[str]) -> str:
    connection = open_index()
    try:
        text = compare_cards(connection, targets)
    finally:
        connection.close()
    return truncate(text, config.max_output())


def refresh(scope: str = "all", progress: Callable[[str], None] | None = None) -> str:
    ensure_index(force=True, scope=scope, progress=progress)
    return "index rebuilt\n" + status()


def status() -> str:
    path = config.db_path()
    if not path.exists():
        return (
            "index: not built\n"
            f"db: {path}\n"
            "run: debtool refresh   (or call deb_refresh)\n"
            "sources: /var/lib/dpkg/status, apt-cache dumpavail, dpkg .list files"
        )

    try:
        connection = connect(path, readonly=True)
    except sqlite3.Error as exc:
        return f"index: unreadable ({exc})\ndb: {path}"

    try:
        def meta(key: str, default: str = "0") -> str:
            try:
                return get_meta(connection, key, default)
            except sqlite3.Error:
                return default

        lines = [
            f"index: built {meta('built_at', 'unknown')}"
            + (" (stale)" if index_is_stale(path) else " (fresh)"),
            f"db: {path} ({human_size(path.stat().st_size)})",
            f"scope: {meta('scope', 'unknown')}",
            f"packages: {meta('packages')} ({meta('binaries')} commands, "
            f"{meta('manpages')} man pages, {meta('desktops')} apps, "
            f"{meta('units')} units, {meta('dbus_services')} dbus services)",
            f"builder: {meta('builder_version', '?')} / debtool {__version__}",
        ]
        installed = meta("installed", "")
        if installed in ("", "0"):
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM packages WHERE installed=1"
            ).fetchone()
            if row is not None:
                installed = str(row["n"])
        if installed:
            lines.insert(3, f"installed: {installed}")
        return "\n".join(lines)
    finally:
        connection.close()


def data_sources() -> str:
    states = helper_states()
    ready = [name for name, state in states.items() if state == "ready"]
    lines = [
        "sources: dpkg status + apt candidate metadata + dpkg file lists "
        "+ man-db + desktop entries + systemd units + D-Bus services",
        "optional helpers ready: " + (", ".join(ready) or "none"),
    ]
    if states.get("apt-file") == "cache":
        lines.append(
            "apt-file: installed but its Contents index is empty; "
            "run `sudo apt-file update` to enable reverse lookup of "
            "not-installed commands."
        )
    if states.get("command-not-found") == "cache":
        lines.append(
            "command-not-found: installed but its database is empty; "
            "run `sudo update-command-not-found` (or `sudo apt update`)."
        )
    missing = [name for name, state in states.items() if state == "install"]
    if "apt-file" in missing or "command-not-found" in missing:
        lines.append(
            "tip: `sudo apt install command-not-found apt-file` plus "
            "`sudo apt update && sudo apt-file update` broadens "
            "reverse lookup of commands that are not installed."
        )
    return "\n".join(lines)
