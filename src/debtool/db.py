"""SQLite schema and connection helpers."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import db_path

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS packages (
    name TEXT PRIMARY KEY,
    version TEXT NOT NULL DEFAULT '',
    available_version TEXT NOT NULL DEFAULT '',
    arch TEXT NOT NULL DEFAULT '',
    installed INTEGER NOT NULL DEFAULT 0,
    section TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    homepage TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    depends TEXT NOT NULL DEFAULT '',
    recommends TEXT NOT NULL DEFAULT '',
    suggests TEXT NOT NULL DEFAULT '',
    provides TEXT NOT NULL DEFAULT '',
    conflicts TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    installed_size INTEGER NOT NULL DEFAULT 0,
    tags TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS packages_installed ON packages(installed);

CREATE TABLE IF NOT EXISTS files (
    path TEXT NOT NULL,
    package TEXT NOT NULL,
    PRIMARY KEY (path, package)
);
CREATE INDEX IF NOT EXISTS files_package ON files(package);
CREATE INDEX IF NOT EXISTS files_path ON files(path);

CREATE TABLE IF NOT EXISTS binaries (
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    package TEXT NOT NULL,
    installed INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (name, path)
);
CREATE INDEX IF NOT EXISTS binaries_package ON binaries(package);
CREATE INDEX IF NOT EXISTS binaries_name ON binaries(name COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS manpages (
    name TEXT NOT NULL,
    section TEXT NOT NULL,
    path TEXT NOT NULL,
    package TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (name, section, path)
);
CREATE INDEX IF NOT EXISTS manpages_name ON manpages(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS manpages_package ON manpages(package);

CREATE TABLE IF NOT EXISTS desktop (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    generic_name TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    exec TEXT NOT NULL DEFAULT '',
    try_exec TEXT NOT NULL DEFAULT '',
    categories TEXT NOT NULL DEFAULT '',
    mime_types TEXT NOT NULL DEFAULT '',
    keywords TEXT NOT NULL DEFAULT '',
    terminal INTEGER NOT NULL DEFAULT 0,
    dbus_activatable INTEGER NOT NULL DEFAULT 0,
    package TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    installed INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS desktop_package ON desktop(package);

CREATE TABLE IF NOT EXISTS units (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL DEFAULT '',
    exec_start TEXT NOT NULL DEFAULT '',
    package TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    installed INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS units_package ON units(package);

CREATE TABLE IF NOT EXISTS dbus_services (
    name TEXT PRIMARY KEY,
    exec TEXT NOT NULL DEFAULT '',
    package TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    installed INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS dbus_package ON dbus_services(package);

CREATE TABLE IF NOT EXISTS man_cache (
    key TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
    kind,
    name,
    package,
    summary,
    body,
    tags,
    installed UNINDEXED,
    tokenize='porter unicode61'
);
"""


def connect(
    path: str | Path | None = None,
    *,
    readonly: bool = False,
) -> sqlite3.Connection:
    target = Path(path) if path is not None else db_path()
    if readonly:
        connection = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(target))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=5000")
    return connection


def create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(SCHEMA_SQL)


def get_meta(connection: sqlite3.Connection, key: str, default: str = "") -> str:
    row = connection.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_meta(connection: sqlite3.Connection, key: str, value: object) -> None:
    connection.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        (key, str(value)),
    )
