"""Command-line interface: human use and debugging of the same index."""

from __future__ import annotations

import argparse
import sys

from . import __version__, api


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="debtool",
        description=(
            "Local, read-only Debian capability index: find commands, apps and "
            "packages by intent, and get compact usage cards."
        ),
    )
    parser.add_argument("--version", action="version", version=f"debtool {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    search = sub.add_parser("search", help="search by intent")
    search.add_argument("query")
    search.add_argument("--kind", default="all", choices=["all", "package", "command", "app", "service"])
    search.add_argument("--installed", default="any", choices=["any", "yes", "no"])
    search.add_argument("-n", "--limit", type=int, default=8)

    card = sub.add_parser("card", help="compact card for one target")
    card.add_argument("target")
    card.add_argument("--kind", default="auto", choices=["auto", "package", "command", "app", "service"])

    man = sub.add_parser("man", help="man-page excerpt")
    man.add_argument("name")
    man.add_argument("--mode", default="synopsis", choices=["synopsis", "examples", "options", "files", "full"])
    man.add_argument("--query", default="")
    man.add_argument("--section", default="")
    man.add_argument("--max-chars", type=int, default=0)

    provides = sub.add_parser("provides", help="package that provides a command or file")
    provides.add_argument("target")

    plan = sub.add_parser("plan", help="simulate an install, print the command")
    plan.add_argument("package")
    plan.add_argument("--no-recommends", action="store_true")

    compare = sub.add_parser("compare", help="compare commands or packages")
    compare.add_argument("targets", nargs="+")

    refresh = sub.add_parser("refresh", help="rebuild the index")
    refresh.add_argument("--scope", default="all", choices=["all", "installed"])

    sub.add_parser("status", help="index status and data sources")

    serve = sub.add_parser("serve", help="run the MCP server on stdio")
    serve.add_argument("--transport", default="stdio", choices=["stdio", "sse", "streamable-http"])
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    sub.add_parser("path", help="print the index path")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "search":
            print(api.search(args.query, kind=args.kind, installed=args.installed, limit=args.limit))
        elif args.command == "card":
            print(api.card(args.target, kind=args.kind))
        elif args.command == "man":
            print(
                api.man(
                    args.name,
                    mode=args.mode,
                    query=args.query,
                    section=args.section or None,
                    max_chars=args.max_chars or None,
                )
            )
        elif args.command == "provides":
            print(api.provides(args.target))
        elif args.command == "plan":
            print(api.plan(args.package, recommends=not args.no_recommends))
        elif args.command == "compare":
            print(api.compare(list(args.targets)))
        elif args.command == "refresh":
            print(api.refresh(scope=args.scope, progress=lambda msg: print(msg, file=sys.stderr)))
        elif args.command == "status":
            print(api.status())
            print(api.data_sources())
        elif args.command == "path":
            from .config import db_path

            print(db_path())
        elif args.command == "serve":
            from .mcp_server import server

            if args.transport == "stdio":
                server.run("stdio")
            elif args.transport == "sse":
                server.run("sse", host=args.host, port=args.port)
            else:
                server.run("streamable-http", host=args.host, port=args.port)
        else:  # pragma: no cover
            parser.error(f"unknown command {args.command}")
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
