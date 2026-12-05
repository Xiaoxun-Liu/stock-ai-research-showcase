"""Command line for the offline runtime.

The process refuses internet sockets before it reads a bundle. Capture
requests are not accepted here: pass an evidence bundle that a host already
wrote to disk.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from research.engine import read, run
from research.errors import ResearchError
from research.model import (
    Bootstrap,
    EvidenceBundleRef,
    ExportReport,
    LiveTick,
    Replay,
    RequestContext,
    RunReport,
    SymbolReport,
)
from research.netguard import install_network_guard


def main(argv=None):
    install_network_guard()
    parser = argparse.ArgumentParser(prog="research")
    commands = parser.add_subparsers(dest="command", required=True)

    run_parser = commands.add_parser("run", help="Commit one evidence bundle")
    run_parser.add_argument("--bundle", required=True)
    run_parser.add_argument("--workspace", required=True)
    run_parser.add_argument("--namespace", required=True)
    run_parser.add_argument("--request-id", required=True)
    run_parser.add_argument("--cutoff", required=True)
    run_parser.add_argument("--decision-session", default="unknown")
    run_parser.add_argument("--intent", choices=("bootstrap", "replay", "live"), default="bootstrap")

    read_parser = commands.add_parser("read", help="Read one committed snapshot")
    read_parser.add_argument("--workspace", required=True)
    read_parser.add_argument("--commit", required=True)
    read_parser.add_argument("--symbol")
    read_parser.add_argument("--format", choices=("json", "markdown", "csv"), default="json")

    args = parser.parse_args(argv)
    os.environ["RESEARCH_WORKSPACE"] = args.workspace
    try:
        if args.command == "run":
            context = RequestContext(args.request_id, args.cutoff, args.decision_session)
            intent = {
                "bootstrap": Bootstrap,
                "replay": Replay,
                "live": LiveTick,
            }[args.intent](args.namespace, context)
            payload = run(EvidenceBundleRef(args.bundle), intent)
            _emit(payload)
            return 0
        query = SymbolReport(args.symbol, args.commit) if args.symbol else (
            ExportReport(args.commit, args.format) if args.format != "json" else RunReport(args.commit)
        )
        payload = read(query)
        if isinstance(payload, dict) and payload.get("format") in {"markdown", "csv"}:
            sys.stdout.write(payload["body"])
            if not payload["body"].endswith("\n"):
                sys.stdout.write("\n")
        else:
            _emit(payload)
        return 0
    except ResearchError as exc:
        _emit(exc.to_dict(), stream=sys.stderr)
        return 1


def _emit(payload, stream=None):
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    print(text, file=stream or sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
