import sqlite3

import pytest

from debtool.db import create_schema


@pytest.fixture()
def conn() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    create_schema(connection)

    packages = [
        # name, version, available, arch, installed, section, summary, description
        ("poppler-utils", "1.0", "1.0", "amd64", 1, "utils", "PDF utilities", "PDF tools"),
        ("pdftotext", "1.0", "1.0", "amd64", 0, "utils", "PDF to text", ""),
        ("ffmpeg", "7.0", "7.0", "amd64", 1, "video", "media converter", "convert audio and video"),
        ("cowsay", "", "3.0", "all", 0, "games", "talking cow", "configurable talking cow"),
        ("qpdf", "", "11.0", "amd64", 0, "utils", "PDF transformations", "inspect and transform PDF files"),
        ("mailer", "", "1.0", "all", 0, "mail", "test mailer", "a mail transport"),
    ]
    for p in packages:
        connection.execute(
            """
            INSERT INTO packages(name, version, available_version, arch, installed,
                                 section, summary, description)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            p,
        )
    connection.execute(
        "UPDATE packages SET provides='mail-transport-agent' WHERE name='mailer'"
    )

    binaries = [
        ("pdftotext", "/usr/bin/pdftotext", "poppler-utils", 1),
        ("ffmpeg", "/usr/bin/ffmpeg", "ffmpeg", 1),
    ]
    connection.executemany(
        "INSERT INTO binaries(name, path, package, installed) VALUES (?,?,?,?)",
        binaries,
    )

    connection.execute(
        "INSERT INTO manpages(name, section, path, package, summary) VALUES (?,?,?,?,?)",
        ("pdftotext", "1", "/usr/share/man/man1/pdftotext.1.gz", "poppler-utils", "PDF to text"),
    )

    connection.execute(
        """
        INSERT INTO desktop(id, name, comment, exec, package, installed)
        VALUES ('org.gnome.baobab.desktop', 'Disk Usage Analyzer', 'Check folder sizes',
                'baobab', 'baobab', 1)
        """
    )
    connection.execute(
        """
        INSERT INTO units(name, description, exec_start, package, installed)
        VALUES ('cups.service', 'CUPS Scheduler', '/usr/sbin/cupsd -l', 'cups', 1)
        """
    )

    fts = [
        ("command", "pdftotext", "poppler-utils", "PDF to text", "PDF text extract", "", 1),
        ("command", "ffmpeg", "ffmpeg", "media converter", "convert audio and video", "", 1),
        ("package", "poppler-utils", "poppler-utils", "PDF utilities", "PDF tools", "", 1),
        ("package", "qpdf", "qpdf", "PDF transformations", "inspect and transform PDF files", "", 0),
        ("package", "cowsay", "cowsay", "talking cow", "configurable talking cow", "", 0),
        ("app", "Disk Usage Analyzer", "baobab", "Check folder sizes", "disk usage folder", "", 1),
        ("service", "cups.service", "cups", "CUPS Scheduler", "/usr/sbin/cupsd -l", "", 1),
    ]
    connection.executemany(
        """
        INSERT INTO search_fts(kind, name, package, summary, body, tags, installed)
        VALUES (?,?,?,?,?,?,?)
        """,
        fts,
    )
    connection.commit()
    yield connection
    connection.close()
