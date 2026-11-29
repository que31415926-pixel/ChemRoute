"""Command-line entry point for ChemRoute and JSON consumers."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

from pypdf.errors import PdfReadError

from .client import Chat
from .discovery import search
from .literature import review
from .routes import find_precedents, plan


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def write_report(report, destination):
    content = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if destination is None:
        print(content, end="")
        return
    # A failed or interrupted run leaves the preceding report intact.
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination.parent, delete=False,
    ) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="chemroute")
    commands = parser.add_subparsers(dest="command", required=True)
    discovery = commands.add_parser("search", help="find Crossref bibliographic candidates")
    discovery.add_argument("query")
    discovery.add_argument("--limit", type=positive, default=10)
    discovery.add_argument("--email")

    precedents = commands.add_parser("precedents", help="find reported structures in a curated dataset")
    precedents.add_argument("product", help="product SMILES")
    precedents.add_argument("--reactant", action="append", default=[], help="repeat for each reactant SMILES")
    precedents.add_argument("--data", type=Path, required=True, help="curated precedents JSON")

    literature = commands.add_parser("review", help="review local full text and supplements")
    literature.add_argument("manifest", type=Path)
    literature.add_argument("--model", default=os.getenv("CHEMROUTE_MODEL"))
    literature.add_argument("--base-url", default=os.getenv("CHEMROUTE_BASE_URL", "http://127.0.0.1:8080/v1"))
    literature.add_argument("--council-chars", type=positive, default=50000)
    literature.add_argument("--timeout", type=positive, default=180, help="seconds per model call")

    routes = commands.add_parser("route", help="generate and review retrosynthetic routes")
    routes.add_argument("target", help="target SMILES")
    routes.add_argument("--config", type=Path, required=True)
    routes.add_argument("--precedents", type=Path)
    routes.add_argument("--aizynthcli", default="aizynthcli")
    routes.add_argument("--timeout", type=positive, default=900, help="seconds per search")

    for command in (discovery, precedents, literature, routes):
        command.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "search":
            report = search(args.query, args.limit, args.email)
        elif args.command == "precedents":
            report = find_precedents(args.product, args.reactant, args.data)
        elif args.command == "review":
            if not args.model:
                literature.error("set --model or CHEMROUTE_MODEL to the model ID exposed by your server")
            chat = Chat(args.base_url, args.model, os.getenv("CHEMROUTE_API_KEY"), args.timeout)
            report = review(args.manifest, chat, args.council_chars)
            report["model"] = args.model
        else:
            report = plan(args.target, args.config, args.precedents, args.aizynthcli, args.timeout)
        write_report(report, args.out)
    except (OSError, ValueError, RuntimeError, KeyError, IndexError, TypeError,
            ImportError, PdfReadError, subprocess.TimeoutExpired) as error:
        print(f"chemroute: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
