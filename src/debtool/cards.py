"""Build compact capability cards for packages, commands, apps and services."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from .man import (
    examples,
    format_options_compact,
    man_text,
    options,
    parse_sections,
    synopsis,
)
from .rfc822 import parse_stanzas
from .search import search_hits
from .sources import package_from_stanza
from .util import basename_if_path, clip_words, collapse_ws, human_kb, human_size, run


def _row_dict(row: sqlite3.Row | None) -> dict[str, object] | None:
    return dict(row) if row is not None else None


def _live_package(name: str) -> dict[str, object] | None:
    result = run(["dpkg-query", "-s", name], timeout=5)
    if result.returncode == 0 and result.stdout.strip():
        stanzas = parse_stanzas(result.stdout)
        if stanzas:
            installed = stanzas[0].get("Status", "").endswith(" installed")
            record = package_from_stanza(stanzas[0], installed=installed)
            if record["name"]:
                return record
    result = run(["apt-cache", "show", name], timeout=5)
    if result.returncode == 0 and result.stdout.strip():
        stanzas = parse_stanzas(result.stdout)
        if stanzas:
            record = package_from_stanza(stanzas[0], installed=False)
            if record["name"]:
                return record
    return None


def _package_row(
    connection: sqlite3.Connection, name: str
) -> dict[str, object] | None:
    row = connection.execute(
        "SELECT * FROM packages WHERE name=? COLLATE NOCASE LIMIT 1", (name,)
    ).fetchone()
    if row is not None:
        return dict(row)
    return _live_package(name)


def _binary_rows(
    connection: sqlite3.Connection, name: str
) -> list[dict[str, object]]:
    rows = connection.execute(
        """
        SELECT name, path, package, installed FROM binaries
        WHERE name=? COLLATE NOCASE
        ORDER BY installed DESC, package
        """,
        (name,),
    ).fetchall()
    return [dict(row) for row in rows]


def _live_binary(name: str, path: str | None = None) -> dict[str, object] | None:
    if path is None:
        path = shutil.which(name)
    if not path or not Path(path).exists():
        return None
    result = run(["dpkg", "-S", path], timeout=5)
    if result.returncode != 0:
        return None
    left = result.stdout.splitlines()[0].split(":", 1)[0]
    package = left.split(",")[0].strip()
    if not package:
        return None
    return {"name": name, "path": path, "package": package, "installed": 1}


def _desktop_row(
    connection: sqlite3.Connection, name: str
) -> dict[str, object] | None:
    row = connection.execute(
        """
        SELECT * FROM desktop
        WHERE id=? COLLATE NOCASE OR name=? COLLATE NOCASE
        ORDER BY CASE WHEN id=? COLLATE NOCASE THEN 0 ELSE 1 END
        LIMIT 1
        """,
        (name, name, name),
    ).fetchone()
    return _row_dict(row)


def _unit_row(
    connection: sqlite3.Connection, name: str
) -> dict[str, object] | None:
    row = connection.execute(
        "SELECT * FROM units WHERE name=? COLLATE NOCASE LIMIT 1", (name,)
    ).fetchone()
    return _row_dict(row)


def _dbus_row(
    connection: sqlite3.Connection, name: str
) -> dict[str, object] | None:
    row = connection.execute(
        "SELECT * FROM dbus_services WHERE name=? COLLATE NOCASE LIMIT 1", (name,)
    ).fetchone()
    return _row_dict(row)


def resolve_target(
    connection: sqlite3.Connection,
    target: str,
    kind: str = "auto",
) -> dict[str, object] | None:
    """Resolve a command, package, desktop ID or service name."""

    target = target.strip()
    if not target:
        return None
    kind = kind.strip().lower()
    if kind not in {"auto", "package", "command", "app", "service"}:
        raise ValueError("kind must be auto, package, command, app or service")

    base = basename_if_path(target)
    explicit_path = target if "/" in target else None

    if kind in {"auto", "command"}:
        rows = _binary_rows(connection, base)
        if rows:
            return {
                "kind": "command",
                "name": base,
                "package": rows[0]["package"],
                "binary": rows[0],
                "binaries": rows,
            }
        if explicit_path:
            live = _live_binary(base, explicit_path)
        else:
            live = _live_binary(base)
        if live:
            return {
                "kind": "command",
                "name": base,
                "package": live["package"],
                "binary": live,
                "binaries": [live],
            }
        man = connection.execute(
            "SELECT name, package FROM manpages WHERE name=? COLLATE NOCASE LIMIT 1",
            (base,),
        ).fetchone()
        if man is not None and kind == "command":
            return {
                "kind": "command",
                "name": str(man["name"]),
                "package": str(man["package"]),
                "binary": None,
                "binaries": [],
            }

    if kind in {"auto", "package"}:
        record = _package_row(connection, base)
        if record is not None and record.get("name"):
            return {
                "kind": "package",
                "name": str(record["name"]),
                "package": str(record["name"]),
                "record": record,
            }

    if kind in {"auto", "app"}:
        desktop = _desktop_row(connection, base)
        if desktop is not None:
            return {
                "kind": "app",
                "name": str(desktop["name"]),
                "package": str(desktop["package"]),
                "desktop": desktop,
            }

    if kind in {"auto", "service"}:
        unit = _unit_row(connection, base)
        if unit is not None:
            return {
                "kind": "service",
                "name": str(unit["name"]),
                "package": str(unit["package"]),
                "unit": unit,
            }
        dbus = _dbus_row(connection, base)
        if dbus is not None:
            return {
                "kind": "service",
                "name": str(dbus["name"]),
                "package": str(dbus["package"]),
                "dbus": dbus,
            }

    return None


def _package_lines(record: dict[str, object]) -> list[str]:
    name = str(record.get("name", ""))
    installed = bool(record.get("installed"))
    version = str(record.get("version", ""))
    available_version = str(record.get("available_version", ""))
    if installed:
        head = f"## package: {name} (installed {version})"
        if available_version and available_version != version:
            head += f" — candidate {available_version}"
    else:
        head = f"## package: {name} (available {available_version or version})"
    lines = [head]
    summary = str(record.get("summary", "")).strip()
    if summary:
        lines.append(summary)
    description = str(record.get("description", "")).strip()
    if description:
        useful = "\n".join(
            line for line in description.splitlines() if line.strip()
        )
        lines.append(clip_words(useful.replace("\n", " "), 420))
    return lines


def package_card(
    connection: sqlite3.Connection, name: str
) -> str:
    record = _package_row(connection, name)
    if record is None:
        return f"(package '{name}' not found)"
    package_name = str(record["name"])
    lines = _package_lines(record)

    binaries = [
        str(row["name"])
        for row in connection.execute(
            "SELECT name FROM binaries WHERE package=? ORDER BY name", (package_name,)
        )
    ]
    if binaries:
        shown = ", ".join(binaries[:20])
        if len(binaries) > 20:
            shown += f", +{len(binaries) - 20} more"
        lines.append(f"binaries: {shown}")

    desktops = connection.execute(
        "SELECT id, name FROM desktop WHERE package=? ORDER BY name", (package_name,)
    ).fetchall()
    if desktops:
        apps = [f"{row['name']} ({row['id']})" for row in desktops[:6]]
        if len(desktops) > 6:
            apps.append(f"+{len(desktops) - 6} more")
        lines.append(f"apps: {', '.join(apps)}")

    manpages = connection.execute(
        "SELECT name, section FROM manpages WHERE package=? ORDER BY name, section",
        (package_name,),
    ).fetchall()
    if manpages:
        names = []
        seen = set()
        for row in manpages:
            item = str(row["name"])
            if item not in seen:
                seen.add(item)
                names.append(item)
        lines.append("man: " + ", ".join(f"man {item}" for item in names[:8]))

    units = [
        str(row["name"])
        for row in connection.execute(
            "SELECT name FROM units WHERE package=? ORDER BY name", (package_name,)
        )
    ]
    if units:
        lines.append("services: " + ", ".join(units[:8]))

    if not record.get("installed"):
        lines.append(f"install: sudo apt install {package_name}")
    if record.get("homepage"):
        lines.append(f"homepage: {record['homepage']}")
    size_bits = []
    if int(record.get("installed_size", 0) or 0):
        size_bits.append(f"{human_kb(int(record['installed_size']))} installed")
    if int(record.get("size", 0) or 0):
        size_bits.append(f"{human_size(int(record['size']))} download")
    if size_bits:
        lines.append("size: " + ", ".join(size_bits))

    if binaries:
        lines.append(f'hint: deb_card("{binaries[0]}") for usage.')
    else:
        lines.append(
            f'hint: not installed; deb_install_plan("{package_name}") for the exact command.'
        )
    return "\n".join(lines)


def _command_summary(
    record: dict[str, object] | None,
    man_sections: dict[str, str] | None,
) -> str:
    if man_sections:
        name_line = collapse_ws(man_sections.get("NAME", ""))
        if " - " in name_line:
            return name_line.split(" - ", 1)[1].strip()
        if name_line:
            return name_line
    if record:
        return str(record.get("summary", "")).strip()
    return ""


def command_card(
    connection: sqlite3.Connection,
    name: str,
) -> str:
    rows = _binary_rows(connection, name)
    binary = rows[0] if rows else None
    if binary is None:
        live = _live_binary(name)
        if live:
            binary = live
            rows = [live]
    package_name = str(binary["package"]) if binary else ""
    record = _package_row(connection, package_name) if package_name else None

    text = man_text(name, connection=connection)
    sections = parse_sections(text) if text else None
    name_line, syn = synopsis(sections) if sections else ("", "")
    summary = _command_summary(record, sections)
    installed = bool(binary and binary.get("installed", 1))

    lines = [f"## command: {name}"]
    if record:
        status = "installed" if record.get("installed") else "available"
        version = str(
            record.get("version") if record.get("installed") else record.get("available_version")
        )
        lines.append(f"package: {package_name} ({status} {version})")
    elif package_name:
        lines.append(f"package: {package_name}")
    if summary:
        lines.append(summary)
    if syn:
        lines.append(f"use: {syn}")

    if text:
        compact = format_options_compact(options(text, limit=10), max_items=7)
        if compact:
            lines.append(f"opts: {compact}")
        example_text = examples(text, limit=2, max_chars=750)
        if example_text:
            lines.append("common:")
            lines.extend(f"  {line}" for line in example_text.splitlines())

    related = [
        str(row["name"])
        for row in connection.execute(
            "SELECT name FROM binaries WHERE package=? AND name<>? ORDER BY name",
            (package_name, name),
        )
    ]
    if related:
        lines.append("see: " + ", ".join(related[:8]))

    desktop = connection.execute(
        """
        SELECT id, name FROM desktop
        WHERE package=? OR name=? COLLATE NOCASE
        ORDER BY name LIMIT 1
        """,
        (package_name, name),
    ).fetchone()
    if desktop is not None:
        lines.append(f"app: {desktop['name']} → gtk-launch {desktop['id']}")

    if text:
        lines.append(f"docs: man {name}")
    else:
        lines.append(f"docs: {name} --help (no indexed man page)")

    if record and not record.get("installed"):
        lines.append(f"install: sudo apt install {package_name}")
    elif not installed:
        lines.append(f"hint: not installed; deb_install_plan(\"{package_name or name}\")")
    else:
        lines.append(
            f'hint: deb_man("{name}", mode="examples") for more invocations; '
            f'deb_card("{package_name}") for the package.'
        )

    if len(rows) > 1:
        others = sorted({str(row["package"]) for row in rows if row["package"] != package_name})
        if others:
            lines.append("also: " + ", ".join(others[:5]))
    return "\n".join(lines)


def app_card(
    connection: sqlite3.Connection,
    desktop: dict[str, object],
) -> str:
    package_name = str(desktop.get("package", ""))
    record = _package_row(connection, package_name) if package_name else None
    lines = [f"## app: {desktop['name']}"]
    if record:
        status = "installed" if record.get("installed") else "available"
        lines.append(
            f"package: {package_name} ({status} {record.get('version') or record.get('available_version')})"
        )
    elif package_name:
        lines.append(f"package: {package_name}")
    if desktop.get("comment"):
        lines.append(str(desktop["comment"]))
    lines.append(f"launch: gtk-launch {desktop['id']}")
    if desktop.get("exec"):
        lines.append(f"exec: {desktop['exec']}")
    if desktop.get("categories"):
        lines.append(f"categories: {desktop['categories']}")
    if desktop.get("mime_types"):
        lines.append(f"mime: {desktop['mime_types']}")
    lines.append(f"terminal: {'yes' if int(desktop.get('terminal', 0)) else 'no'}")
    if desktop.get("dbus_activatable"):
        lines.append("dbus-activatable: yes")
    if record and not record.get("installed"):
        lines.append(f"install: sudo apt install {package_name}")
    lines.append("note: debtool only prints launch commands; it does not start apps.")
    return "\n".join(lines)


def service_card(
    connection: sqlite3.Connection,
    name: str,
) -> str:
    unit = _unit_row(connection, name)
    if unit is not None:
        package_name = str(unit.get("package", ""))
        record = _package_row(connection, package_name) if package_name else None
        lines = [f"## service: {unit['name']}"]
        if package_name:
            lines.append(f"package: {package_name}")
        if unit.get("description"):
            lines.append(str(unit["description"]))
        if unit.get("exec_start"):
            lines.append(f"exec: {unit['exec_start']}")
        user_unit = "/.config/systemd/user/" in str(unit.get("path", ""))
        scope = " --user" if user_unit else ""
        lines.append(f"control: systemctl{scope} status|start|stop|enable {unit['name']}")
        if record and not record.get("installed"):
            lines.append(f"install: sudo apt install {package_name}")
        lines.append("note: debtool only prints control commands; it does not change services.")
        return "\n".join(lines)

    dbus = _dbus_row(connection, name)
    if dbus is not None:
        package_name = str(dbus.get("package", ""))
        lines = [f"## dbus service: {dbus['name']}"]
        if package_name:
            lines.append(f"package: {package_name}")
        if dbus.get("exec"):
            lines.append(f"exec: {dbus['exec']}")
        lines.append(f"inspect: busctl --user list | grep -F {dbus['name']}")
        lines.append("note: debtool does not talk to D-Bus; inspect it with busctl.")
        return "\n".join(lines)

    return f"(service '{name}' not found)"


def card_for(
    connection: sqlite3.Connection,
    target: str,
    kind: str = "auto",
) -> str:
    resolved = resolve_target(connection, target, kind=kind)
    if resolved is None:
        suggestions = search_hits(connection, target, limit=3)
        if suggestions:
            names = ", ".join(f'"{item["name"]}"' for item in suggestions)
            return f"(not found: {target}; did you mean {names}?)"
        return f"(not found: {target})"

    if resolved["kind"] == "command":
        return command_card(connection, str(resolved["name"]))
    if resolved["kind"] == "package":
        return package_card(connection, str(resolved["name"]))
    if resolved["kind"] == "app":
        return app_card(connection, dict(resolved["desktop"]))  # type: ignore[arg-type]
    if resolved["kind"] == "service":
        if "unit" in resolved:
            return service_card(connection, str(resolved["name"]))
        dbus = dict(resolved["dbus"])  # type: ignore[arg-type]
        package_name = str(dbus.get("package", ""))
        lines = [f"## dbus service: {dbus['name']}"]
        if package_name:
            lines.append(f"package: {package_name}")
        if dbus.get("exec"):
            lines.append(f"exec: {dbus['exec']}")
        lines.append(f"inspect: busctl --user list | grep -F {dbus['name']}")
        lines.append("note: debtool does not talk to D-Bus; inspect it with busctl.")
        return "\n".join(lines)
    return f"(not found: {target})"


def compare_cards(
    connection: sqlite3.Connection,
    targets: list[str],
) -> str:
    if len(targets) < 2:
        return "error: compare needs at least two targets"
    if len(targets) > 6:
        return "error: compare accepts at most six targets"

    lines: list[str] = []
    for target in targets:
        resolved = resolve_target(connection, target)
        if resolved is None:
            lines.append(f"{target} -> not found")
            continue
        package_name = str(resolved.get("package", ""))
        record = _package_row(connection, package_name) if package_name else None
        if record is None:
            lines.append(f"{target} -> not found")
            continue
        installed = bool(record.get("installed"))
        status = "installed" if installed else "available"
        binary_count = connection.execute(
            "SELECT COUNT(*) AS n FROM binaries WHERE package=?", (package_name,)
        ).fetchone()["n"]
        size_kb = int(record.get("installed_size", 0) or 0)
        size = human_kb(size_kb) if size_kb else human_size(int(record.get("size", 0) or 0))
        summary = clip_words(str(record.get("summary", "")), 70)
        bins = f"{binary_count} bins" if installed else "not installed"
        lines.append(
            f"{target} -> {package_name} ({status}, {size}, {bins}) — {summary}"
        )
        if not installed:
            lines.append(f"  install: sudo apt install {package_name}")
    return "\n".join(lines)
