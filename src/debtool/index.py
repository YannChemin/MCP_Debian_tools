"""Build and maintain the local SQLite capability index."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from . import __version__, config
from .db import SCHEMA_VERSION, connect, create_schema, set_meta
from .sources import (
    best_whatis,
    collect_artifacts,
    load_available,
    load_installed,
    merge_packages,
    read_alternatives,
    read_file_lists,
    scan_dbus_services,
    scan_desktop_files,
    scan_unit_files,
    whatis_entries,
)
from .util import clip, dir_max_mtime, file_mtime, now_iso

Progress = Callable[[str], None] | None


def _notify(progress: Progress, message: str) -> None:
    if progress is not None:
        try:
            progress(message)
        except Exception:
            pass


def source_mtime() -> float:
    """Latest mtime of the package metadata that feeds the index."""

    values = [
        file_mtime("/var/lib/dpkg/status"),
        dir_max_mtime("/var/lib/apt/lists"),
        file_mtime("/etc/apt/sources.list"),
        dir_max_mtime("/etc/apt/sources.list.d"),
    ]
    return max(values or [0.0])


def _read_meta(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        connection = connect(path, readonly=True)
    except sqlite3.Error:
        return {}
    try:
        rows = connection.execute("SELECT key, value FROM meta").fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}
    except sqlite3.Error:
        return {}
    finally:
        connection.close()


def index_is_stale(path: Path | None = None) -> bool:
    target = path or config.db_path()
    if not target.exists():
        return True
    meta = _read_meta(target)
    if not meta or meta.get("schema_version") != str(SCHEMA_VERSION):
        return True
    try:
        built_epoch = float(meta.get("built_epoch", "0"))
        indexed_source_mtime = float(meta.get("source_mtime", "0"))
    except ValueError:
        return True
    if built_epoch <= 0:
        return True
    ttl = config.index_ttl()
    if ttl and time.time() - built_epoch > ttl:
        return True
    return source_mtime() > indexed_source_mtime + 2.0


def _lock_path(target: Path) -> Path:
    return target.with_name(target.name + ".lock")


def ensure_index(force: bool = False, scope: str = "all", progress: Progress = None) -> Path:
    """Return a usable index path, building it when necessary."""

    target = config.db_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    if not force and target.exists():
        meta = _read_meta(target)
        if meta and meta.get("schema_version") == str(SCHEMA_VERSION):
            if not config.auto_refresh() or not index_is_stale(target):
                return target

    # Serialise index builders.  A second process waits, then notices that the
    # first one already produced a fresh index.
    try:
        import fcntl

        lock_file = _lock_path(target).open("w")
        fcntl.flock(lock_file, fcntl.LOCK_EX)
    except (ImportError, OSError):
        lock_file = None

    try:
        if not force and target.exists():
            meta = _read_meta(target)
            if meta and meta.get("schema_version") == str(SCHEMA_VERSION):
                if not config.auto_refresh() or not index_is_stale(target):
                    return target
        _notify(progress, "building index...")
        build_index(scope=scope, progress=progress)
        return target
    finally:
        if lock_file is not None:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
            except OSError:
                pass
            lock_file.close()


def build_index(scope: str = "all", progress: Progress = None) -> dict[str, object]:
    """Build a complete index atomically and return basic counts."""

    if scope not in {"all", "installed"}:
        raise ValueError("scope must be 'all' or 'installed'")

    target = config.db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(str(tmp) + suffix).unlink()
        except FileNotFoundError:
            pass

    started = time.time()
    connection = sqlite3.connect(str(tmp))
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        PRAGMA temp_store=MEMORY;
        PRAGMA cache_size=-200000;
        """
    )
    create_schema(connection)

    try:
        _notify(progress, "reading installed packages")
        installed = load_installed()
        available = {}
        if scope == "all":
            _notify(progress, "reading apt package metadata")
            available = load_available()
        packages = merge_packages(installed, available)

        _notify(progress, "reading installed file lists")
        files_by_package = read_file_lists()
        path_to_package, binaries, manpages = collect_artifacts(files_by_package)
        binaries.extend(read_alternatives(path_to_package))

        # Keep one command per (name, path).
        unique_binaries: dict[tuple[str, str], dict[str, object]] = {}
        for binary in binaries:
            unique_binaries[(str(binary["name"]), str(binary["path"]))] = binary
        binaries = list(unique_binaries.values())

        _notify(progress, "reading desktop entries and services")
        desktops = scan_desktop_files(path_to_package)
        units = scan_unit_files(path_to_package)
        dbus_services = scan_dbus_services(path_to_package)

        _notify(progress, "reading man-page summaries")
        entries = whatis_entries(str(binary["name"]) for binary in binaries)
        summaries = best_whatis(entries)
        for manpage in manpages:
            manpage["summary"] = entries.get(
                (str(manpage["name"]), str(manpage["section"])), ""
            )

        _notify(progress, "writing packages")
        package_rows = []
        for record in packages.values():
            package_rows.append(
                (
                    record.get("name", ""),
                    record.get("version", ""),
                    record.get("available_version", ""),
                    record.get("arch", ""),
                    int(record.get("installed", 0) or 0),
                    record.get("section", ""),
                    record.get("priority", ""),
                    record.get("summary", ""),
                    record.get("description", ""),
                    record.get("homepage", ""),
                    record.get("source", ""),
                    record.get("depends", ""),
                    record.get("recommends", ""),
                    record.get("suggests", ""),
                    record.get("provides", ""),
                    record.get("conflicts", ""),
                    int(record.get("size", 0) or 0),
                    int(record.get("installed_size", 0) or 0),
                    record.get("tags", ""),
                    record.get("filename", ""),
                )
            )
        connection.executemany(
            """
            INSERT OR REPLACE INTO packages(
                name, version, available_version, arch, installed, section,
                priority, summary, description, homepage, source, depends,
                recommends, suggests, provides, conflicts, size, installed_size,
                tags, filename
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            package_rows,
        )

        _notify(progress, "writing files")
        file_rows: list[tuple[str, str]] = []
        seen_files: set[tuple[str, str]] = set()
        for package, paths in files_by_package.items():
            for path in paths:
                key = (path, package)
                if key not in seen_files:
                    seen_files.add(key)
                    file_rows.append(key)
        connection.executemany(
            "INSERT OR IGNORE INTO files(path, package) VALUES (?, ?)", file_rows
        )

        _notify(progress, "writing commands and man pages")
        connection.executemany(
            """
            INSERT OR IGNORE INTO binaries(name, path, package, installed)
            VALUES (?, ?, ?, ?)
            """,
            [
                (
                    str(binary["name"]),
                    str(binary["path"]),
                    str(binary["package"]),
                    int(binary.get("installed", 1) or 1),
                )
                for binary in binaries
            ],
        )
        connection.executemany(
            """
            INSERT OR IGNORE INTO manpages(name, section, path, package, summary)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    str(manpage["name"]),
                    str(manpage["section"]),
                    str(manpage["path"]),
                    str(manpage["package"]),
                    str(manpage.get("summary", "")),
                )
                for manpage in manpages
            ],
        )

        _notify(progress, "writing desktop entries and services")
        connection.executemany(
            """
            INSERT OR REPLACE INTO desktop(
                id, name, generic_name, comment, exec, try_exec, categories,
                mime_types, keywords, terminal, dbus_activatable, package, path,
                installed
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            [
                (
                    desktop["id"],
                    desktop["name"],
                    desktop["generic_name"],
                    desktop["comment"],
                    desktop["exec"],
                    desktop["try_exec"],
                    desktop["categories"],
                    desktop["mime_types"],
                    desktop["keywords"],
                    int(desktop["terminal"]),
                    int(desktop["dbus_activatable"]),
                    desktop["package"],
                    desktop["path"],
                    int(desktop["installed"]),
                )
                for desktop in desktops
            ],
        )
        connection.executemany(
            """
            INSERT OR REPLACE INTO units(
                name, description, exec_start, package, path, installed
            ) VALUES (?,?,?,?,?,?)
            """,
            [
                (
                    unit["name"],
                    unit["description"],
                    unit["exec_start"],
                    unit["package"],
                    unit["path"],
                    int(unit["installed"]),
                )
                for unit in units
            ],
        )
        connection.executemany(
            """
            INSERT OR REPLACE INTO dbus_services(
                name, exec, package, path, installed
            ) VALUES (?,?,?,?,?)
            """,
            [
                (
                    service["name"],
                    service["exec"],
                    service["package"],
                    service["path"],
                    int(service["installed"]),
                )
                for service in dbus_services
            ],
        )

        _notify(progress, "writing search index")
        search_rows: list[tuple[str, str, str, str, str, str, int]] = []
        seen_search: set[tuple[str, str, str]] = set()

        def add_search(
            kind: str,
            name: str,
            package: str,
            summary: str,
            body: str,
            tags: str,
            installed: int,
        ) -> None:
            key = (kind, name, package)
            if not name or key in seen_search:
                return
            seen_search.add(key)
            search_rows.append(
                (
                    kind,
                    name,
                    package,
                    clip(summary, 300),
                    clip(body, 5000),
                    clip(tags, 1500),
                    int(installed),
                )
            )

        for package in packages.values():
            name = str(package.get("name", ""))
            add_search(
                "package",
                name,
                name,
                str(package.get("summary", "")),
                str(package.get("description", "")),
                str(package.get("tags", "")),
                int(package.get("installed", 0) or 0),
            )

        for binary in binaries:
            name = str(binary["name"])
            package_name = str(binary["package"])
            package = packages.get(package_name)
            if not package:
                continue
            body = " ".join(
                part
                for part in (
                    str(package.get("summary", "")),
                    str(package.get("description", "")),
                    str(package.get("tags", "")),
                )
                if part
            )
            add_search(
                "command",
                name,
                package_name,
                summaries.get(name) or str(package.get("summary", "")),
                body,
                str(package.get("tags", "")),
                1,
            )

        for desktop in desktops:
            add_search(
                "app",
                str(desktop["name"]),
                str(desktop["package"]),
                str(desktop["comment"] or desktop["generic_name"] or desktop["name"]),
                " ".join(
                    part
                    for part in (
                        str(desktop["exec"]),
                        str(desktop["generic_name"]),
                        str(desktop["comment"]),
                        str(desktop["mime_types"]),
                    )
                    if part
                ),
                " ".join(
                    part
                    for part in (
                        str(desktop["categories"]),
                        str(desktop["keywords"]),
                    )
                    if part
                ),
                1,
            )

        for unit in units:
            add_search(
                "service",
                str(unit["name"]),
                str(unit["package"]),
                str(unit["description"] or unit["name"]),
                str(unit["exec_start"]),
                "systemd service unit",
                1,
            )

        for service in dbus_services:
            add_search(
                "service",
                str(service["name"]),
                str(service["package"]),
                str(service["exec"] or service["name"]),
                "",
                "dbus service",
                1,
            )

        connection.executemany(
            """
            INSERT INTO search_fts(kind, name, package, summary, body, tags, installed)
            VALUES (?,?,?,?,?,?,?)
            """,
            search_rows,
        )

        set_meta(connection, "schema_version", SCHEMA_VERSION)
        set_meta(connection, "builder_version", __version__)
        set_meta(connection, "built_at", now_iso())
        set_meta(connection, "built_epoch", time.time())
        set_meta(connection, "source_mtime", source_mtime())
        set_meta(connection, "scope", scope)
        set_meta(connection, "packages", len(packages))
        set_meta(
            connection,
            "installed",
            sum(1 for package in packages.values() if package.get("installed")),
        )
        set_meta(connection, "binaries", len(binaries))
        set_meta(connection, "manpages", len(manpages))
        set_meta(connection, "desktops", len(desktops))
        set_meta(connection, "units", len(units))
        set_meta(connection, "dbus_services", len(dbus_services))
        connection.commit()
        connection.close()

        os.replace(tmp, target)
    except Exception:
        try:
            connection.close()
        except Exception:
            pass
        for suffix in ("", "-wal", "-shm"):
            try:
                Path(str(tmp) + suffix).unlink()
            except FileNotFoundError:
                pass
        raise

    elapsed = time.time() - started
    stats = {
        "scope": scope,
        "packages": len(packages),
        "installed": sum(1 for p in packages.values() if p.get("installed")),
        "binaries": len(binaries),
        "manpages": len(manpages),
        "desktops": len(desktops),
        "units": len(units),
        "dbus_services": len(dbus_services),
        "elapsed": elapsed,
        "db": str(target),
    }
    _notify(progress, f"index built in {elapsed:.1f}s")
    return stats
