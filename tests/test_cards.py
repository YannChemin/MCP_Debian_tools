from debtool.cards import compare_cards, package_card
from debtool.provides import format_providers


def test_package_card_lists_binaries(conn):
    text = package_card(conn, "poppler-utils")
    assert "## package: poppler-utils (installed 1.0)" in text
    assert "pdftotext" in text
    assert "hint: deb_card" in text


def test_package_card_offers_install_for_available(conn):
    text = package_card(conn, "cowsay")
    assert "available 3.0" in text
    assert "sudo apt install cowsay" in text


def test_compare_marks_missing_binaries(conn):
    text = compare_cards(conn, ["pdftotext", "qpdf"])
    assert "poppler-utils (installed" in text
    assert "qpdf (available" in text
    assert "not installed" in text
    assert "sudo apt install qpdf" in text


def test_compare_needs_two(conn):
    assert compare_cards(conn, ["cowsay"]).startswith("error:")
    assert compare_cards(conn, ["a", "b", "c", "d", "e", "f", "g"]).startswith("error:")


def test_format_providers_installed_and_available():
    text = format_providers(
        "pdftotext",
        [
            {"name": "poppler-utils", "installed": 1, "summary": "PDF utilities"},
            {"name": "some-pdf", "installed": 0, "summary": "other", "source": "apt-file"},
        ],
    )
    assert "poppler-utils (installed)" in text
    assert "some-pdf (available, via apt-file)" in text
    assert "sudo apt install some-pdf" in text
