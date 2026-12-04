from debtool.util import (
    clean_text,
    clip,
    clip_words,
    human_kb,
    human_size,
    valid_command_name,
    valid_package_name,
)


def test_clip_and_clip_words():
    assert clip("abcdef", 10) == "abcdef"
    assert clip("abcdef", 4) == "abc…"
    assert clip_words("one two three four", 12) == "one two…"
    assert clip_words("short", 20) == "short"


def test_human_sizes():
    assert human_size(0) == "0 B"
    assert human_size(1536) == "1.5 KB"
    assert human_kb(1024) == "1.0 MB"


def test_clean_text_strips_escapes_and_overstrike():
    assert clean_text("\x1b[1mbold\x1b[0m") == "bold"
    assert clean_text("a\x08b") == "b"


def test_name_validation():
    assert valid_package_name("libfoo2:amd64")
    assert valid_package_name("cowsay")
    assert not valid_package_name("-oops")
    assert not valid_package_name("a b")
    assert valid_command_name("pip3.13")
    assert not valid_command_name("bad/cmd")
