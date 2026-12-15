"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path

import uvicorn

from .audio import HOP_SECONDS, Framer, decode
from .capture import list_devices
from .cloud import Cloud
from .config import Config, ConfigError, load_config
from .detector import BarkGate, Detector
from .notify import Alert, Notifier, NtfySender
from .push import WebPushSender
from .replay import load_esc50, load_labeled, load_urbansound8k, report, score_clips
from .runner import Runner
from .server import create_app
from .store import Store
from .upkeep import Upkeep


def cmd_replay(args: argparse.Namespace) -> None:
    load = {"esc50": load_esc50, "urbansound8k": load_urbansound8k, "labeled": load_labeled}[
        args.dataset
    ]
    print(report(score_clips(load(args.root), Detector()), args.config.detector))


def cmd_score(args: argparse.Namespace) -> None:
    detector, gate = Detector(), BarkGate(args.config.detector)
    for i, frame in enumerate(Framer().push(decode(args.file))):
        score = detector.score(frame)
        flag = "  BARKING" if gate.push(score) else ""
        print(f"{i * HOP_SECONDS:7.2f}s  {score:.2f}  {'#' * round(score * 40)}{flag}")


def cmd_devices(args: argparse.Namespace) -> None:
    print(list_devices())


def cmd_test_alert(args: argparse.Namespace) -> None:
    alert, notify = Alert("BarkWatch test", "Alerts are working."), args.config.notify
    store = Store(args.config.data_path)
    push = WebPushSender(store, notify.push_contact)
    phones = len(push.subscriptions())
    if not phones and not notify.ntfy_topic:
        raise ConfigError("turn alerts on in the app, or set notify.ntfy_topic, first")
    if phones:
        push(alert)
    if notify.ntfy_topic:
        NtfySender(notify)(alert)
    print(f"sent to {phones} app(s)" + (" and ntfy" if notify.ntfy_topic else ""))


def cmd_setup_s3(args: argparse.Namespace) -> None:
    if not args.config.storage.bucket:
        raise ConfigError("set storage.bucket first")
    store = Store(args.config.data_path)
    cloud = Cloud(args.config.storage, store)
    cloud.create_bucket()
    store.close()
    print("The bucket is ready. Give the detector its own AWS user with only this policy:\n")
    print(cloud.user_policy())


def web_server(
    config: Config, store: Store, cloud: Cloud | None, push: WebPushSender
) -> uvicorn.Server:
    app = create_app(config, store, cloud, push)
    options = uvicorn.Config(app, host="127.0.0.1", port=config.server.port, log_level="warning")
    return uvicorn.Server(options)


def cmd_serve(args: argparse.Namespace) -> None:
    store = Store(args.config.data_path)
    cloud = Cloud(args.config.storage, store) if args.config.storage.bucket else None
    print(f"http://localhost:{args.config.server.port}")
    push = WebPushSender(store, args.config.notify.push_contact)
    web_server(args.config, store, cloud, push).run()


def cmd_run(args: argparse.Namespace) -> None:
    store = Store(args.config.data_path)
    notify = args.config.notify
    push = WebPushSender(store, notify.push_contact)
    notifier = Notifier(notify, [push, NtfySender(notify)] if notify.ntfy_topic else [push])
    cloud = Cloud(args.config.storage, store) if args.config.storage.bucket else None
    upkeep = Upkeep(args.config, store, cloud)
    runner = Runner(
        args.config,
        store,
        notifier,
        on_ready=lambda episode_id: upkeep.nudge(),
        on_part=cloud.upload_part if cloud else None,
    )
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: runner.stopping.set())
    upkeep.start()
    if args.config.server.enabled:
        server = web_server(args.config, store, cloud, push)
        threading.Thread(target=server.run, name="web", daemon=True).start()
    try:
        runner.run_forever()
    finally:
        runner.close()
        notifier.close()
        upkeep.stop()
        store.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="barkwatch", description=__doc__)
    parser.add_argument("-c", "--config", type=Path, help="YAML settings file")
    commands = parser.add_subparsers(required=True, metavar="command")

    p = commands.add_parser("replay", help="measure accuracy on a labeled dataset")
    p.add_argument("dataset", choices=["esc50", "urbansound8k", "labeled"])
    p.add_argument("root", type=Path, help="unpacked dataset folder")
    p.set_defaults(run=cmd_replay)

    p = commands.add_parser("score", help="print dog scores for one audio or video file")
    p.add_argument("file", type=Path)
    p.set_defaults(run=cmd_score)

    p = commands.add_parser("devices", help="list cameras and microphones")
    p.set_defaults(run=cmd_devices)

    p = commands.add_parser("test-alert", help="send a test notification to the phone")
    p.set_defaults(run=cmd_test_alert)

    p = commands.add_parser("setup-s3", help="create the private bucket for clips")
    p.set_defaults(run=cmd_setup_s3)

    p = commands.add_parser("serve", help="serve the app without using the camera")
    p.set_defaults(run=cmd_serve)

    p = commands.add_parser("run", help="listen, and record a clip whenever the dog barks")
    p.set_defaults(run=cmd_run)

    args = parser.parse_args(argv)
    try:
        args.config = load_config(args.config)
    except (ConfigError, OSError) as e:
        sys.exit(f"barkwatch: {e}")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        args.run(args)
    except ConfigError as e:
        sys.exit(f"barkwatch: {e}")
