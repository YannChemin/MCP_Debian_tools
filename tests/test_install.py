from debtool.install import _parse_simulation, format_install_plan

SAMPLE = """\
Reading package lists...
The following NEW packages will be installed:
  cowsay libtext-charwidth-perl
0 upgraded, 2 newly installed, 0 to remove and 1 not upgraded.
Need to get 84.2 kB of archives.
After this operation, 250 kB of additional disk space will be used.
"""


def test_parse_apt_simulation():
    parsed = _parse_simulation(SAMPLE)
    assert parsed["new"] == ["cowsay", "libtext-charwidth-perl"]
    assert parsed["summary"].startswith("0 upgraded, 2 newly installed")
    assert "Need to get" in parsed["download"]
    assert "After this operation" in parsed["disk"]


def test_parse_apt_error():
    parsed = _parse_simulation("E: Unable to locate package nope\n")
    assert parsed["error"] == "E: Unable to locate package nope"


def test_format_install_plan_installed():
    text = format_install_plan(
        {
            "package": "cowsay",
            "installed": "3.0",
            "candidate": "3.0",
            "state": "installed",
            "message": "cowsay is already installed (3.0); no action needed.",
        }
    )
    assert "already installed" in text


def test_format_install_plan_has_safety_note():
    text = format_install_plan(
        {
            "package": "cowsay",
            "installed": "",
            "candidate": "3.0",
            "state": "install",
            "command": "sudo apt install cowsay",
            "simulation": {"summary": "0 upgraded, 1 newly installed"},
            "returncode": 0,
        }
    )
    assert "command: sudo apt install cowsay" in text
    assert "never runs sudo" in text


def test_format_install_plan_error_with_suggestions():
    text = format_install_plan(
        {
            "error": "package nope not found",
            "suggestions": ["nope2 — a thing"],
        }
    )
    assert "error:" in text
    assert "- nope2 — a thing" in text
