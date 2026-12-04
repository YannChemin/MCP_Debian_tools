"""Find the package that provides a command or file."""

from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path

from .sources import (
    apt_file_cache_ready,
    command_not_found_db_ready,
    helper_states,
)
from .util import clean_text, run

COMMAND_NOT_FOUND_DB = Path("/var/lib/command-not-found/commands.db")


def _package_info(
    connection: sqlite3.Connection,
    names: list[str],
) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for name in names:
        name = name.strip()
        if not name:
            continue
        row = connection.execute(
            "SELECT name, version, available_version, summary, installed FROM packages WHERE name=? COLLATE NOCASE LIMIT 1",
            (name,),
        ).fetchone()
        if row is not None:
            out[str(row["name"])] = dict(row)
        else:
            out.setdefault(
                name,
                {
                    "name": name,
                    "version": "",
                    "available_version": "",
                    "summary": "",
                    "installed": 0,
                },
            )
    return out


def _from_dpkg_s(path: str) -> list[str]:
    result = run(["dpkg", "-S", path], timeout=5)
    if result.returncode != 0:
        return []
    packages: list[str] = []
    for line in result.stdout.splitlines():
        left = line.split(":", 1)[0]
        for item in left.split(","):
            item = item.strip()
            if item:
                packages.append(item)
    return packages


_APT_RE = re.compile(r"([.^$*+?{}\[\]\\|()])")


def _apt_expr(pattern: str) -> str:
    """Turn a command or file into an anchored apt-file regex.

    apt-file matches substrings by default, so ``bin/rg`` also matches
    ``usr/bin/rgdal`` and buries the real answer.  Anchoring on the path
    end (and any of the three binary directories) makes ``rg`` resolve to
    ``ripgrep`` alone.
    """

    if pattern.startswith("bin/"):
        name = _APT_RE.sub(r"\\\1", pattern[4:])
        return rf"(^|/)(usr/)?(s?bin|games)/{name}$"
    path = _APT_RE.sub(r"\\\1", pattern.lstrip("/"))
    return rf"(^|/){path}$"


def _from_apt_file(pattern: str) -> list[str]:
    if not shutil.which("apt-file") or not apt_file_cache_ready():
        return []
    result = run(
        ["apt-file", "-x", "search", "--package-only", _apt_expr(pattern)],
        timeout=40,
    )
    if result.returncode != 0:
        return []
    packages: list[str] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            line = line.split(":", 1)[0]
        packages.append(line)
    return packages


def _from_command_not_found(command: str) -> list[str]:
    if not command_not_found_db_ready():
        return []
    try:
        connection = sqlite3.connect(
            f"file:{COMMAND_NOT_FOUND_DB}?mode=ro", uri=True
        )
        rows = connection.execute(
            """
            SELECT p.name
            FROM commands c JOIN packages p ON p.pkgID=c.pkgID
            WHERE c.command=? COLLATE NOCASE
            """,
            (command,),
        ).fetchall()
        connection.close()
        return [str(row[0]) for row in rows if row and row[0]]
    except sqlite3.Error:
        return []


def _from_appstream(command: str) -> list[str]:
    if not shutil.which("appstreamcli"):
        return []
    result = run(["appstreamcli", "what-provides", "bin", command], timeout=10)
    if result.returncode != 0 or not result.stdout.strip():
        return []
    packages: list[str] = []
    for line in result.stdout.splitlines()[:5]:
        component = line.strip()
        if not component or " " in component:
            continue
        detail = run(["appstreamcli", "get", component], timeout=10)
        match = re.search(r"<pkgname>([^<]+)</pkgname>", detail.stdout)
        if match:
            packages.append(match.group(1).strip())
    return packages


def find_providers(
    connection: sqlite3.Connection,
    target: str,
) -> list[dict[str, object]]:
    target = target.strip()
    if not target:
        return []

    found: dict[str, dict[str, object]] = {}

    def add(package: str, source: str, path: str = "") -> None:
        package = package.strip()
        if not package:
            return
        item = found.setdefault(
            package,
            {
                "name": package,
                "source": source,
                "path": path,
                "version": "",
                "available_version": "",
                "summary": "",
                "installed": 0,
            },
        )
        if source == "installed":
            item["installed"] = 1

    if "/" in target:
        rows = connection.execute(
            "SELECT package FROM files WHERE path=?", (target,)
        ).fetchall()
        for row in rows:
            add(str(row["package"]), "installed", target)
        for package in _from_dpkg_s(target):
            add(package, "installed", target)
        if not found:
            for package in _from_apt_file(target):
                add(package, "apt-file", target)
    else:
        rows = connection.execute(
            "SELECT package, path FROM binaries WHERE name=? COLLATE NOCASE",
            (target,),
        ).fetchall()
        for row in rows:
            add(str(row["package"]), "installed", str(row["path"]))
        path = shutil.which(target)
        if path and not found:
            for package in _from_dpkg_s(path):
                add(package, "installed", path)
        for package in _from_command_not_found(target):
            add(package, "command-not-found")
        if not found:
            for package in _from_apt_file(f"bin/{target}"):
                add(package, "apt-file")
        if not found:
            for package in _from_appstream(target):
                add(package, "appstream")

    # Last resort: a package whose name is exactly the requested command.
    if not found:
        row = connection.execute(
            "SELECT name FROM packages WHERE name=? COLLATE NOCASE LIMIT 1", (target,)
        ).fetchone()
        if row is not None:
            add(str(row["name"]), "name-match")

    # Virtual packages (Provides: mail-transport-agent, www-browser, ...).
    if "/" not in target:
        wanted = target.split("(", 1)[0].strip()
        rows = connection.execute(
            "SELECT name, provides FROM packages WHERE provides LIKE ? LIMIT 50",
            (f"%{wanted}%",),
        ).fetchall()
        for row in rows:
            for entry in str(row["provides"] or "").split(","):
                name = entry.strip().split("(", 1)[0].split()[0] if entry.strip() else ""
                if name == wanted:
                    add(str(row["name"]), "virtual", wanted)
                    break

    info = _package_info(connection, list(found))
    for name, record in info.items():
        item = found.get(name)
        if item is None:
            continue
        for key in ("version", "available_version", "summary", "installed"):
            if record.get(key) not in (None, ""):
                item[key] = record[key]

    result = list(found.values())
    result.sort(
        key=lambda item: (
            -int(item.get("installed", 0)),
            str(item.get("name", "")),
        )
    )
    return result


def _no_provider_hint(target: str) -> str:
    states = helper_states()
    if states.get("apt-file") == "cache":
        return (
            "apt-file is installed but its Contents index is empty; run "
            "`sudo apt-file update` to search packages that are not installed."
        )
    if (
        states.get("apt-file") == "install"
        or states.get("command-not-found") == "install"
    ):
        return (
            "install the optional helpers `sudo apt install command-not-found "
            "apt-file` and run `sudo apt update && sudo apt-file update` for "
            "full available-command coverage."
        )
    return (
        f'try deb_search("{target}") for a description-based match, or the '
        "exact file path if you know it."
    )


def format_providers(target: str, providers: list[dict[str, object]]) -> str:
    if not providers:
        return (
            f'No provider found for "{target}".\n' + _no_provider_hint(target)
        )

    lines: list[str] = []
    shown = providers[:12]
    for item in shown:
        status = "installed" if int(item.get("installed", 0)) else "available"
        line = f"{target} -> {item['name']} ({status}"
        source = str(item.get("source", ""))
        if source and source != "installed":
            line += f", via {source}"
        line += ")"
        if item.get("summary"):
            line += f" — {clean_text(str(item['summary']))[:100]}"
        lines.append(line)
        if not int(item.get("installed", 0)):
            lines.append(f"  install: sudo apt install {item['name']}")
    if len(providers) > len(shown):
        lines.append(
            f"+{len(providers) - len(shown)} more providers; narrow the name or "
            "use deb_search."
        )
    return "\n".join(lines)


def provides_text(
    connection: sqlite3.Connection,
    target: str,
) -> str:
    return format_providers(target, find_providers(connection, target))
