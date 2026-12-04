from pathlib import Path

from debtool.rfc822 import parse_stanzas
from debtool.sources import (
    best_whatis,
    package_from_stanza,
    parse_desktop_file,
    parse_man_path,
    parse_unit_file,
)


def test_package_from_stanza_splits_description():
    stanza = next(
        iter(
            parse_stanzas(
                """Package: foo
Version: 1.0
Architecture: amd64
Description: summary line
 body line
 .
 second paragraph
Homepage: https://example.com
"""
            )
        )
    )
    record = package_from_stanza(stanza, installed=True)
    assert record["name"] == "foo"
    assert record["summary"] == "summary line"
    assert "body line" in record["description"]
    assert record["installed"] == 1
    assert record["homepage"] == "https://example.com"


def test_parse_man_path():
    assert parse_man_path("/usr/share/man/man1/ls.1.gz") == ("ls", "1")
    assert parse_man_path("/usr/share/man/fr/man5/foo.5.xz") == ("foo", "5")
    assert parse_man_path("/usr/bin/ls") is None
    assert parse_man_path("/usr/share/man/man1/README") is None


def test_parse_desktop_file(tmp_path: Path):
    entry = tmp_path / "thing.desktop"
    entry.write_text(
        """[Desktop Entry]
Type=Application
Name=Thing
GenericName=Doer
Comment=Does things
Exec=thing %U
Categories=Utility;FileTools;
Keywords=do;stuff;
Terminal=false
NoDisplay=false
""",
        encoding="utf-8",
    )
    record = parse_desktop_file(entry, package="thing")
    assert record is not None
    assert record["name"] == "Thing"
    assert record["categories"] == "Utility FileTools"
    assert record["keywords"] == "do stuff"
    assert record["terminal"] == 0

    hidden = tmp_path / "hidden.desktop"
    hidden.write_text("[Desktop Entry]\nType=Application\nName=H\nNoDisplay=true\n")
    assert parse_desktop_file(hidden) is None


def test_parse_unit_file(tmp_path: Path):
    unit = tmp_path / "demo.service"
    unit.write_text(
        "[Unit]\nDescription=Demo daemon\n\n[Service]\nExecStart=/usr/bin/demo --run\n"
    )
    record = parse_unit_file(unit, package="demo")
    assert record is not None
    assert record["description"] == "Demo daemon"
    assert record["exec_start"] == "/usr/bin/demo --run"


def test_best_whatis_prefers_command_sections():
    entries = {
        ("tool", "5"): "config file",
        ("tool", "1"): "the command",
        ("tool", "8"): "admin command",
    }
    assert best_whatis(entries)["tool"] == "the command"


def test_helper_states_distinguish_install_from_empty_cache(monkeypatch, tmp_path):
    from debtool import sources

    monkeypatch.setattr(sources, "APT_LISTS_DIR", tmp_path / "lists")
    monkeypatch.setattr(sources, "COMMAND_NOT_FOUND_DB", tmp_path / "commands.db")
    monkeypatch.setattr(
        sources,
        "optional_tools",
        lambda: {"apt-file": True, "command-not-found": True},
    )
    assert sources.helper_states() == {
        "apt-file": "cache",
        "command-not-found": "cache",
    }

    (tmp_path / "lists").mkdir()
    (tmp_path / "lists" / "deb_dists_trixie_Contents-amd64.lz4").write_bytes(b"x")
    (tmp_path / "commands.db").write_bytes(b"x" * 32)
    assert sources.helper_states() == {
        "apt-file": "ready",
        "command-not-found": "ready",
    }
