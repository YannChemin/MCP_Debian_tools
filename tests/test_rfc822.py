from debtool.rfc822 import parse_stanzas


def test_parse_two_stanzas_with_continuation():
    text = """Package: foo
Version: 1.0
Description: short summary
 long line one
 .
 long line two

Package: bar
Version: 2.0
Depends: foo (>= 1.0),
 baz
"""
    stanzas = parse_stanzas(text)
    assert [s["Package"] for s in stanzas] == ["foo", "bar"]
    assert stanzas[0]["Description"] == "short summary\nlong line one\n.\nlong line two"
    assert stanzas[1]["Depends"] == "foo (>= 1.0),\nbaz"


def test_ignores_blank_lines_and_missing_colon():
    text = "\n\nPackage: foo\nnot a field\n\n"
    stanzas = parse_stanzas(text)
    assert len(stanzas) == 1
    assert stanzas[0]["Package"] == "foo"
