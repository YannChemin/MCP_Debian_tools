"""Read Debian package, file, man-page, desktop and service metadata."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

from .config import system_arch
from .rfc822 import parse_stanzas, read_stanzas
from .util import clean_text, have, run

BIN_DIRS = {
    "/bin",
    "/sbin",
    "/usr/bin",
    "/usr/sbin",
    "/usr/games",
    "/usr/local/bin",
    "/usr/local/sbin",
}

MAN_SECTION_RE = re.compile(r"^[1-9][a-z0-9]*$")
DESKTOP_DIRS = [
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local/share/applications",
]
UNIT_DIRS = [
    Path("/usr/lib/systemd/system"),
    Path("/lib/systemd/system"),
    Path("/etc/systemd/system"),
    Path.home() / ".config/systemd/user",
]
UNIT_SUFFIXES = {
    ".service",
    ".timer",
    ".socket",
    ".target",
    ".mount",
    ".path",
}
DBUS_DIRS = [
    Path("/usr/share/dbus-1/services"),
    Path("/usr/share/dbus-1/system-services"),
    Path("/usr/local/share/dbus-1/services"),
    Path("/usr/local/share/dbus-1/system-services"),
    Path.home() / ".local/share/dbus-1/services",
]


def _int(value: object, default: int = 0) -> int:
    try:
        return int(str(value).strip() or default)
    except (TypeError, ValueError):
        return default


def _description_parts(stanza: dict[str, str]) -> tuple[str, str]:
    raw = stanza.get("Description-en") or stanza.get("Description") or ""
    lines = raw.splitlines()
    if not lines:
        return stanza.get("Summary", "").strip(), ""
    summary = lines[0].strip()
    body: list[str] = []
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == ".":
            body.append("")
        else:
            body.append(stripped)
    while body and not body[0]:
        body.pop(0)
    while body and not body[-1]:
        body.pop()
    return summary, "\n".join(body)


def package_from_stanza(
    stanza: dict[str, str],
    *,
    installed: bool = False,
    available_version: str | None = None,
) -> dict[str, object]:
    """Turn one dpkg/Packages stanza into the flat record used by the index."""

    summary, description = _description_parts(stanza)
    source = stanza.get("Source", "").strip()
    source = re.sub(r"\s*\([^)]*\)\s*$", "", source).strip()
    tags = " ".join((stanza.get("Tag") or "").split())
    version = stanza.get("Version", "").strip()
    return {
        "name": stanza.get("Package", "").strip(),
        "version": version,
        "available_version": available_version if available_version is not None else version,
        "arch": stanza.get("Architecture", "").strip(),
        "installed": 1 if installed else 0,
        "section": stanza.get("Section", "").strip(),
        "priority": stanza.get("Priority", "").strip(),
        "summary": summary,
        "description": description,
        "homepage": stanza.get("Homepage", "").strip(),
        "source": source,
        "depends": stanza.get("Depends", "").strip(),
        "recommends": stanza.get("Recommends", "").strip(),
        "suggests": stanza.get("Suggests", "").strip(),
        "provides": stanza.get("Provides", "").strip(),
        "conflicts": " ".join(
            part
            for part in (
                stanza.get("Conflicts", "").strip(),
                stanza.get("Breaks", "").strip(),
            )
            if part
        ),
        "size": _int(stanza.get("Size", 0)),
        "installed_size": _int(stanza.get("Installed-Size", 0)),
        "tags": tags,
        "filename": stanza.get("Filename", "").strip(),
    }


def load_installed(path: str | Path = "/var/lib/dpkg/status") -> dict[str, dict[str, object]]:
    """Read installed packages from dpkg's status database."""

    status_path = Path(path)
    if not status_path.exists():
        return {}
    out: dict[str, dict[str, object]] = {}
    ranks: dict[str, int] = {}
    host = system_arch()
    for stanza in read_stanzas(status_path):
        if not stanza.get("Status", "").strip().endswith(" installed"):
            continue
        record = package_from_stanza(stanza, installed=True)
        name = str(record["name"])
        if not name:
            continue
        arch = str(record["arch"])
        rank = 3 if arch == host else 2 if arch == "all" else 1
        if name not in out or rank > ranks.get(name, -1):
            out[name] = record
            ranks[name] = rank
    return out


def _arch_rank(arch: str) -> int:
    host = system_arch()
    if arch == host:
        return 3
    if arch == "all":
        return 2
    if arch in ("any", "source"):
        return 1
    return 0


def load_available() -> dict[str, dict[str, object]]:
    """Read the apt candidate metadata for every package name.

    ``apt-cache dumpavail`` emits one stanza per package *per architecture*
    (and sometimes per suite).  We keep the host architecture first, then
    ``all``, then anything else.  This matches the candidate apt would pick
    for the common case without paying for 70k ``apt-cache policy`` calls.
    """

    result = run(["apt-cache", "dumpavail"], timeout=90)
    if result.returncode != 0 or not result.stdout.strip():
        return {}

    out: dict[str, dict[str, object]] = {}
    ranks: dict[str, int] = {}
    for stanza in parse_stanzas(result.stdout):
        record = package_from_stanza(stanza, installed=False)
        name = str(record["name"])
        if not name:
            continue
        rank = _arch_rank(str(record["arch"]))
        if name not in out or rank > ranks.get(name, -1):
            out[name] = record
            ranks[name] = rank
    return out


def merge_packages(
    installed: dict[str, dict[str, object]],
    available: dict[str, dict[str, object]],
) -> dict[str, dict[str, object]]:
    """Merge installed and available records, keeping dpkg's version authoritative."""

    merged: dict[str, dict[str, object]] = {
        name: dict(record) for name, record in available.items()
    }
    for name, record in installed.items():
        base = merged.get(name)
        if base is None:
            merged[name] = dict(record)
            continue
        available_version = str(base.get("available_version") or base.get("version") or "")
        item = dict(base)
        item.update(
            {
                key: value
                for key, value in record.items()
                if value not in ("", 0, None) or key in {"installed", "version"}
            }
        )
        item["installed"] = 1
        item["version"] = record.get("version", "")
        item["available_version"] = available_version
        # The installed status file has no Tag field; keep apt's tags and sizes.
        for key in ("tags", "size", "filename", "homepage", "section", "priority"):
            if not item.get(key) and base.get(key):
                item[key] = base[key]
        merged[name] = item
    return merged


def read_file_lists(info_dir: str | Path = "/var/lib/dpkg/info") -> dict[str, list[str]]:
    """Read every installed package's file list directly from dpkg's info dir."""

    out: dict[str, list[str]] = {}
    root = Path(info_dir)
    if not root.is_dir():
        return out
    for list_file in root.glob("*.list"):
        package = list_file.name[:-5]
        if ":" in package:
            package = package.split(":", 1)[0]
        try:
            lines = list_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        paths = [line.strip() for line in lines if line.strip()]
        if paths:
            out.setdefault(package, []).extend(paths)
    return out


def parse_man_path(path: str) -> tuple[str, str] | None:
    """Return (name, section) for a man page path, or None."""

    if "/share/man/" not in path:
        return None
    filename = Path(path).name
    for suffix in (".gz", ".xz", ".bz2", ".zst"):
        if filename.endswith(suffix):
            filename = filename[: -len(suffix)]
            break
    if "." not in filename:
        return None
    name, section = filename.rsplit(".", 1)
    if not name or not MAN_SECTION_RE.fullmatch(section):
        return None
    return name, section


def collect_artifacts(
    files_by_package: dict[str, list[str]],
) -> tuple[
    dict[str, str],
    list[dict[str, object]],
    list[dict[str, object]],
]:
    """Return (path->package, binaries, manpages) from installed file lists."""

    path_to_package: dict[str, str] = {}
    for package, paths in files_by_package.items():
        for path in paths:
            path_to_package.setdefault(path, package)

    binaries: list[dict[str, object]] = []
    manpages: list[dict[str, object]] = []
    seen_binaries: set[tuple[str, str, str]] = set()
    seen_manpages: set[tuple[str, str, str]] = set()

    for path, package in path_to_package.items():
        parent = str(Path(path).parent)
        if parent in BIN_DIRS:
            name = Path(path).name
            if name and not name.startswith(".") and os.access(path, os.X_OK):
                key = (name, path, package)
                if key not in seen_binaries:
                    seen_binaries.add(key)
                    binaries.append(
                        {
                            "name": name,
                            "path": path,
                            "package": package,
                            "installed": 1,
                        }
                    )
        parsed = parse_man_path(path)
        if parsed:
            name, section = parsed
            key = (name, section, path)
            if key not in seen_manpages:
                seen_manpages.add(key)
                manpages.append(
                    {
                        "name": name,
                        "section": section,
                        "path": path,
                        "package": package,
                        "summary": "",
                    }
                )
    return path_to_package, binaries, manpages


def read_alternatives(path_to_package: dict[str, str]) -> list[dict[str, object]]:
    """Add update-alternatives names (cc, awk, editor, ...) as commands."""

    result = run(["update-alternatives", "--get-selections"], timeout=5)
    if result.returncode != 0:
        return []
    out: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        name, _mode, target = parts[0], parts[1], parts[2]
        package = path_to_package.get(target)
        if not package:
            continue
        if not os.access(target, os.X_OK):
            continue
        key = (name, target)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "name": name,
                "path": target,
                "package": package,
                "installed": 1,
            }
        )
    return out


def _unescape_desktop(value: str) -> str:
    value = value.replace("\\\\", "\\")
    value = value.replace("\\s", " ")
    value = value.replace("\\n", "\n")
    value = value.replace("\\t", "\t")
    value = value.replace("\\r", "\r")
    value = value.replace("\\;", ";")
    return value


def parse_desktop_file(
    path: str | Path,
    package: str = "",
    desktop_id: str | None = None,
) -> dict[str, object] | None:
    """Parse one .desktop entry, keeping only application entries."""

    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    data: dict[str, str] = {}
    section: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        if section != "Desktop Entry" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in data:
            data[key] = _unescape_desktop(value.strip())

    if data.get("Type", "Application") != "Application":
        return None
    if data.get("NoDisplay", "").lower() == "true":
        return None
    if data.get("Hidden", "").lower() == "true":
        return None
    name = data.get("Name", "").strip()
    if not name:
        return None

    if desktop_id is None:
        desktop_id = file_path.name
    return {
        "id": desktop_id,
        "name": name,
        "generic_name": data.get("GenericName", "").strip(),
        "comment": data.get("Comment", "").strip(),
        "exec": data.get("Exec", "").strip(),
        "try_exec": data.get("TryExec", "").strip(),
        "categories": " ".join(data.get("Categories", "").replace(";", " ").split()),
        "mime_types": " ".join(data.get("MimeType", "").replace(";", " ").split()),
        "keywords": " ".join(data.get("Keywords", "").replace(";", " ").split()),
        "terminal": 1 if data.get("Terminal", "").lower() == "true" else 0,
        "dbus_activatable": 1
        if data.get("DBusActivatable", "").lower() == "true"
        else 0,
        "package": package,
        "path": str(file_path),
        "installed": 1,
    }


def scan_desktop_files(path_to_package: dict[str, str]) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    seen: set[str] = set()
    for directory in DESKTOP_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.desktop")):
            if str(path) in seen:
                continue
            seen.add(str(path))
            try:
                desktop_id = str(path.relative_to(directory)).replace("/", "-")
            except ValueError:
                desktop_id = path.name
            record = parse_desktop_file(
                path,
                package=path_to_package.get(str(path), ""),
                desktop_id=desktop_id,
            )
            if record:
                out.append(record)
    return out


def parse_unit_file(
    path: str | Path,
    package: str = "",
) -> dict[str, object] | None:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    description = ""
    exec_start = ""
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Description=") and not description:
            description = line.split("=", 1)[1].strip()
        elif line.startswith("ExecStart=") and not exec_start:
            exec_start = line.split("=", 1)[1].strip()
    return {
        "name": file_path.name,
        "description": description,
        "exec_start": exec_start,
        "package": package,
        "path": str(file_path),
        "installed": 1,
    }


def scan_unit_files(path_to_package: dict[str, str]) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    seen: set[str] = set()
    for directory in UNIT_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if not path.is_file() or path.suffix not in UNIT_SUFFIXES:
                continue
            if str(path) in seen:
                continue
            seen.add(str(path))
            record = parse_unit_file(path, package=path_to_package.get(str(path), ""))
            if record:
                out.append(record)
    return out


def parse_dbus_service_file(
    path: str | Path,
    package: str = "",
) -> dict[str, object] | None:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    name = ""
    exec_line = ""
    section: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        if section != "D-BUS Service" or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == "Name" and not name:
            name = value.strip()
        elif key.strip() == "Exec" and not exec_line:
            exec_line = value.strip()
    if not name:
        return None
    return {
        "name": name,
        "exec": exec_line,
        "package": package,
        "path": str(file_path),
        "installed": 1,
    }


def scan_dbus_services(path_to_package: dict[str, str]) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    seen: set[str] = set()
    for directory in DBUS_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.service")):
            if str(path) in seen:
                continue
            seen.add(str(path))
            record = parse_dbus_service_file(
                path, package=path_to_package.get(str(path), "")
            )
            if record:
                out.append(record)
    return out


def _section_rank(section: str) -> int:
    order = {
        "1": 100,
        "8": 95,
        "6": 90,
        "5": 85,
        "7": 80,
        "4": 70,
        "3": 60,
        "2": 50,
        "9": 40,
    }
    return order.get(section[:1], 0)


def whatis_entries(names: Iterable[str]) -> dict[tuple[str, str], str]:
    """Ask man-db's index for one-line command descriptions."""

    unique = sorted({name for name in names if name})
    entries: dict[tuple[str, str], str] = {}
    for start in range(0, len(unique), 400):
        batch = unique[start : start + 400]
        result = run(
            ["whatis", *batch],
            timeout=20,
            env={"MANWIDTH": "1000", "COLUMNS": "1000"},
        )
        for line in result.stdout.splitlines():
            match = re.match(r"^(.+?)\s+\(([^)]+)\)\s+-\s+(.*)$", line.strip())
            if not match:
                continue
            name, section, summary = match.groups()
            summary = clean_text(summary).strip()
            if name and section and summary:
                entries[(name.strip(), section.strip())] = summary
    return entries


def best_whatis(entries: dict[tuple[str, str], str]) -> dict[str, str]:
    best: dict[str, tuple[int, str]] = {}
    for (name, section), summary in entries.items():
        rank = _section_rank(section)
        old = best.get(name)
        if old is None or rank > old[0]:
            best[name] = (rank, summary)
    return {name: value[1] for name, value in best.items()}


APT_LISTS_DIR = Path("/var/lib/apt/lists")
COMMAND_NOT_FOUND_DB = Path("/var/lib/command-not-found/commands.db")


def apt_file_cache_ready() -> bool:
    """True when apt-file has Contents indexes it can actually search."""

    try:
        return any(APT_LISTS_DIR.glob("*Contents*"))
    except OSError:
        return False


def command_not_found_db_ready() -> bool:
    """True when command-not-found has a populated commands database."""

    try:
        return COMMAND_NOT_FOUND_DB.is_file() and COMMAND_NOT_FOUND_DB.stat().st_size > 0
    except OSError:
        return False


def optional_tools() -> dict[str, bool]:
    return {
        "apt-file": have("apt-file"),
        "command-not-found": have("command-not-found"),
        "tldr": have("tldr"),
        "appstreamcli": have("appstreamcli"),
        "man": have("man"),
        "bwrap": have("bwrap"),
    }


def helper_states() -> dict[str, str]:
    """One word per optional helper: ready, install, or cache.

    ``cache`` means the binary is installed but its data is missing, which is
    the common case right after ``apt install apt-file``: the tool looks
    present yet cannot answer anything until its index is downloaded.
    """

    states: dict[str, str] = {}
    for name, installed in optional_tools().items():
        states[name] = "ready" if installed else "install"
    if states.get("apt-file") == "ready" and not apt_file_cache_ready():
        states["apt-file"] = "cache"
    if (
        states.get("command-not-found") == "ready"
        and not command_not_found_db_ready()
    ):
        states["command-not-found"] = "cache"
    return states
