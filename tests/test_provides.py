from debtool.provides import find_providers


def test_finds_installed_command_provider(conn):
    providers = find_providers(conn, "pdftotext")
    assert providers
    assert providers[0]["name"] == "poppler-utils"
    assert providers[0]["installed"] == 1


def test_finds_virtual_package_provider(conn):
    providers = find_providers(conn, "mail-transport-agent")
    names = [item["name"] for item in providers]
    assert "mailer" in names
    assert any(item["source"] == "virtual" for item in providers)


def test_unknown_command(conn):
    assert find_providers(conn, "definitely-not-a-command") == []
