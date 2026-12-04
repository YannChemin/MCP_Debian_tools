from debtool.search import core_terms, query_terms, search_hits


def test_core_terms_drop_stopwords():
    assert core_terms("how do I extract text from a pdf") == ["extract", "text", "pdf"]


def test_intent_expansion_adds_known_tools():
    terms = query_terms("extract text from pdf")
    assert "pdftotext" in terms
    assert terms[0] == "extract"


def test_exact_command_ranks_first(conn):
    hits = search_hits(conn, "pdftotext")
    assert hits[0]["name"] == "pdftotext"
    assert hits[0]["kind"] == "command"
    assert hits[0]["installed"] == 1


def test_intent_search_finds_command(conn):
    hits = search_hits(conn, "extract text from pdf", limit=5)
    assert hits[0]["name"] == "pdftotext"


def test_filters(conn):
    available = search_hits(conn, "pdf", installed="no", limit=10)
    assert all(not hit["installed"] for hit in available)

    commands = search_hits(conn, "pdf", kind="command", limit=10)
    assert commands and all(hit["kind"] == "command" for hit in commands)


def test_no_match(conn):
    assert search_hits(conn, "zzzznotathing") == []
