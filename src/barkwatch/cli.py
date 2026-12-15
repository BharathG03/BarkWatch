"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .audio import HOP_SECONDS, Framer, decode
from .config import ConfigError, load_config
from .detector import BarkGate, Detector
from .replay import load_esc50, load_urbansound8k, report, score_clips


def cmd_replay(args: argparse.Namespace) -> None:
    load = {"esc50": load_esc50, "urbansound8k": load_urbansound8k}[args.dataset]
    print(report(score_clips(load(args.root), Detector()), args.config.detector))


def cmd_score(args: argparse.Namespace) -> None:
    detector, gate = Detector(), BarkGate(args.config.detector)
    for i, frame in enumerate(Framer().push(decode(args.file))):
        score = detector.score(frame)
        flag = "  BARKING" if gate.push(score) else ""
        print(f"{i * HOP_SECONDS:7.2f}s  {score:.2f}  {'#' * round(score * 40)}{flag}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="barkwatch", description=__doc__)
    parser.add_argument("-c", "--config", type=Path, help="YAML settings file")
    commands = parser.add_subparsers(required=True, metavar="command")

    p = commands.add_parser("replay", help="measure accuracy on a labeled dataset")
    p.add_argument("dataset", choices=["esc50", "urbansound8k"])
    p.add_argument("root", type=Path, help="unpacked dataset folder")
    p.set_defaults(run=cmd_replay)

    p = commands.add_parser("score", help="print dog scores for one audio or video file")
    p.add_argument("file", type=Path)
    p.set_defaults(run=cmd_score)

    args = parser.parse_args(argv)
    try:
        args.config = load_config(args.config)
    except (ConfigError, OSError) as e:
        sys.exit(f"barkwatch: {e}")
    args.run(args)
