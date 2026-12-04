from debtool.man import examples, options, parse_sections, synopsis

SAMPLE = """\
EXAMPLE(1)                      User Commands                     EXAMPLE(1)

NAME
       example - do a thing

SYNOPSIS
       example [options] FILE

DESCRIPTION
       Does a thing.  For example:

              $ example FILE

OPTIONS
       -a, --all
              process all items

       -n, --number N
              process N items

ALL OPTIONS
       --dry-run
              show what would happen

       -v, --verbose
              be loud

EXAMPLES
       Convert one file:

              $ example -a one.txt

       Dry run:

              $ example --dry-run one.txt
"""


def test_parse_sections_and_synopsis():
    sections = parse_sections(SAMPLE)
    assert "OPTIONS" in sections
    assert "EXAMPLES" in sections
    name, syn = synopsis(sections)
    assert name.startswith("example - do a thing")
    assert "example [options] FILE" in syn


def test_options_include_variant_sections():
    items = options(SAMPLE)
    tokens = [item["opt"] for item in items]
    assert "--dry-run" in tokens
    assert "-v, --verbose" in tokens


def test_option_query_prefers_name_match():
    items = options(SAMPLE, query="dry")
    assert items and items[0]["opt"] == "--dry-run"


def test_examples_extracted():
    text = examples(SAMPLE)
    assert "$ example -a one.txt" in text
    assert "$ example --dry-run one.txt" in text
