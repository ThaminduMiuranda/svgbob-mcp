"""Command-line entry point for svgbob-mcp."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from mcp.server.transport_security import TransportSecuritySettings

from svgbob_mcp import __version__
from svgbob_mcp.server import create_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="svgbob-mcp",
        description="MCP server that renders ASCII/Unicode diagrams to SVG in Markdown via svgbob.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP transport protocol (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host for streamable-http transport (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Bind port for streamable-http transport (default: 8000).",
    )
    parser.add_argument(
        "--stateless",
        action="store_true",
        help="Run Streamable HTTP in stateless mode (recommended for Cloudflare MCP Portal).",
    )
    parser.add_argument(
        "--json-response",
        action="store_true",
        help="Return application/json instead of SSE streams on Streamable HTTP.",
    )
    parser.add_argument(
        "--remote",
        action="store_true",
        help="Disable filesystem tools and redact server binary paths.",
    )
    parser.add_argument(
        "--allowed-root",
        default=os.environ.get("SVGBOB_ALLOWED_ROOT"),
        help=(
            "Restrict local filesystem tools to this directory (also reads SVGBOB_ALLOWED_ROOT)."
        ),
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        dest="allowed_hosts",
        default=None,
        help=(
            "Allowed Host header for DNS rebinding protection on Streamable HTTP "
            "(repeatable, e.g. --allowed-host svgbob.example.com). "
            "Required when tunneling to 127.0.0.1 with cloudflared."
        ),
    )
    parser.add_argument(
        "--allowed-origin",
        action="append",
        dest="allowed_origins",
        default=None,
        help="Allowed Origin header for DNS rebinding protection (repeatable).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"svgbob-mcp {__version__}",
    )
    return parser


def build_transport_security(
    allowed_hosts: list[str] | None,
    allowed_origins: list[str] | None,
) -> TransportSecuritySettings | None:
    if not allowed_hosts and not allowed_origins:
        return None
    hosts = list(allowed_hosts or [])
    if "127.0.0.1:*" not in hosts:
        hosts.append("127.0.0.1:*")
    if "localhost:*" not in hosts:
        hosts.append("localhost:*")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=list(allowed_origins or []),
    )


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    allowed_root = Path(args.allowed_root).expanduser().resolve() if args.allowed_root else None
    server = create_server(remote_mode=args.remote, allowed_root=allowed_root)

    if args.transport == "streamable-http":
        transport_security = build_transport_security(args.allowed_hosts, args.allowed_origins)
        print(
            f"Starting svgbob-mcp streamable-http server on http://{args.host}:{args.port}/mcp "
            f"(stateless={args.stateless}, json_response={args.json_response}, "
            f"remote={args.remote})",
            file=sys.stderr,
        )
        server.run(
            transport="streamable-http",
            host=args.host,
            port=args.port,
            stateless_http=args.stateless,
            json_response=args.json_response,
            transport_security=transport_security,
        )
    else:
        server.run(transport="stdio")


if __name__ == "__main__":
    main()
