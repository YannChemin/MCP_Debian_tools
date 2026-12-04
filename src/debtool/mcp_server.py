"""MCP server exposing the Debian capability index.

The surface is deliberately small and read-only.  Tools return compact
Markdown cards; a caller never has to read a whole man page or package list to
decide what to run.
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__, api

INSTRUCTIONS = """\
Local Debian package and command discovery. Read-only: nothing is installed,
started or changed; install plans only print a command for the user to run.

Use this order, cheapest first:
1. deb_search(intent) — find commands/packages by what you want to do.
2. deb_card(name) — usage, package, binaries, man pages for one hit.
3. deb_man(name, mode="examples"|"synopsis"|"options") — focused excerpts.
4. deb_provides(command) — which package provides a command.
5. deb_install_plan(package) — exact `sudo apt install ...` command.

Prefer installed tools. If a package is available but not installed, ask the
user to run the printed command; never assume you may install it.
"""

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)

server = MCPServer(
    name="debtool",
    title="Debian tool discovery",
    version=__version__,
    instructions=INSTRUCTIONS,
)


@server.tool(annotations=READ_ONLY)
def deb_search(
    query: Annotated[
        str,
        Field(
            description=(
                "What you want to do, in plain words (e.g. 'extract text from pdf', "
                "'trim video', 'disk usage'). Commands, apps and packages are searched."
            )
        ),
    ],
    kind: Annotated[
        str,
        Field(description="Filter: all, package, command, app or service."),
    ] = "all",
    installed: Annotated[
        str,
        Field(description="Filter: any, yes (installed only) or no (available only)."),
    ] = "any",
    limit: Annotated[int, Field(description="Maximum hits (1-25).")] = 8,
) -> str:
    """Find Debian commands, applications or packages for an intent."""
    return api.search(query, kind=kind, installed=installed, limit=limit)


@server.tool(annotations=READ_ONLY)
def deb_card(
    target: Annotated[
        str,
        Field(description="Command, package, desktop ID or service name."),
    ],
    kind: Annotated[
        str,
        Field(description="auto, package, command, app or service."),
    ] = "auto",
) -> str:
    """Compact usage card for one command, package, app or service."""
    return api.card(target, kind=kind)


@server.tool(annotations=READ_ONLY)
def deb_man(
    name: Annotated[str, Field(description="Command or man-page name.")],
    mode: Annotated[
        str,
        Field(
            description=(
                "synopsis (default), examples, options, files or full. "
                "Start with synopsis or examples; full is large."
            )
        ),
    ] = "synopsis",
    query: Annotated[
        str,
        Field(description="For mode=options: only options matching these words."),
    ] = "",
    section: Annotated[
        str,
        Field(description="Optional man section, e.g. '1' or '5'."),
    ] = "",
    max_chars: Annotated[
        int,
        Field(description="Maximum characters to return (default 12000)."),
    ] = 0,
) -> str:
    """Focused excerpt from a man page instead of the whole page."""
    return api.man(
        name,
        mode=mode,
        query=query,
        section=section or None,
        max_chars=max_chars or None,
    )


@server.tool(annotations=READ_ONLY)
def deb_provides(
    target: Annotated[
        str,
        Field(description="Command name (e.g. 'pdftotext') or absolute file path."),
    ],
) -> str:
    """Which package provides a command or file (installed or available)."""
    return api.provides(target)


@server.tool(annotations=READ_ONLY)
def deb_install_plan(
    package: Annotated[
        str,
        Field(description="Package name, or a command that resolves to one package."),
    ],
    recommends: Annotated[
        bool,
        Field(description="Include recommended packages in the plan."),
    ] = True,
) -> str:
    """Simulate an install and print the exact sudo command for the user."""
    return api.plan(package, recommends=recommends)


@server.tool(annotations=READ_ONLY)
def deb_compare(
    targets: Annotated[
        list[str],
        Field(description="Two to six commands or packages to compare."),
    ],
) -> str:
    """Compare candidates: installed state, size, binary count, summary."""
    return api.compare(list(targets))


@server.tool(annotations=READ_ONLY)
def deb_status() -> str:
    """Index freshness, size and counts; optional helper availability."""
    return api.status() + "\n" + api.data_sources()


@server.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def deb_refresh(
    scope: Annotated[
        str,
        Field(description="'all' (installed + available, ~30s) or 'installed' (fast)."),
    ] = "all",
) -> str:
    """Rebuild the local index. Only call when deb_status reports it is stale."""
    return api.refresh(scope=scope)


@server.resource(
    "deb://status",
    name="debtool-status",
    description="Index status and data sources.",
    mime_type="text/plain",
)
def status_resource() -> str:
    return api.status() + "\n" + api.data_sources()


@server.resource(
    "deb://installed",
    name="debtool-installed",
    description="Installed packages, one compact line each.",
    mime_type="text/plain",
)
def installed_resource() -> str:
    connection = api.open_index()
    try:
        total = connection.execute(
            "SELECT COUNT(*) AS n FROM packages WHERE installed=1"
        ).fetchone()["n"]
        rows = connection.execute(
            "SELECT name, version, summary FROM packages "
            "WHERE installed=1 ORDER BY name LIMIT 500"
        ).fetchall()
    finally:
        connection.close()
    header = (
        f"# installed packages (showing {len(rows)} of {total}; "
        'use deb_search(installed="yes") for the rest)\n'
        if total > len(rows)
        else f"# installed packages ({total})\n"
    )
    return header + "\n".join(
        f"{row['name']} {row['version']} — {row['summary']}" for row in rows
    )


@server.prompt()
def find_debian_tool(task: str) -> str:
    """Guided workflow: turn a task into the right Debian tool."""
    return (
        f"Task: {task}\n\n"
        "Use the debtool tools:\n"
        "1. deb_search with a plain-language intent. Prefer hits marked installed.\n"
        '2. deb_card on the best hit. If it is a command, note "use:" and "opts:".\n'
        '3. deb_man(mode="examples") for copyable invocations.\n'
        "4. If nothing is installed, deb_install_plan(package), then ask the user "
        "to run the printed command. Do not run sudo yourself.\n"
        "Reply with: the chosen tool, why, one or two exact commands, and any "
        "install step."
    )


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
