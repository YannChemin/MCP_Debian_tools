"""Parser for Debian RFC822 control files (dpkg status, Packages)."""

from __future__ import annotations

from pathlib import Path


def parse_stanzas(text: str) -> list[dict[str, str]]:
    """Parse blank-line separated RFC822 stanzas.

    Continuation lines are folded into the previous field.  That is enough for
    Debian package metadata: descriptions keep their bullets, Tag fields keep
    their whitespace-separated values.
    """

    stanzas: list[dict[str, str]] = []
    current: dict[str, str] = {}
    last_key: str | None = None

    for raw in text.splitlines():
        line = raw.rstrip("\n")
        if not line.strip():
            if current:
                stanzas.append(current)
                current = {}
                last_key = None
            continue

        if line[0] in " \t" and last_key:
            current[last_key] = (current[last_key] + "\n" + line.strip()).strip("\n")
            continue

        if ":" in line:
            key, value = line.split(":", 1)
            key = key.strip()
            if key:
                current[key] = value.strip()
                last_key = key

    if current:
        stanzas.append(current)
    return stanzas


def read_stanzas(path: str | Path) -> list[dict[str, str]]:
    return parse_stanzas(Path(path).read_text(encoding="utf-8", errors="replace"))
