import json
import threading
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer  # HTTPServer does a slow hostname lookup

import pytest

from barkwatch import notify
from barkwatch.config import NotifyConfig
from barkwatch.notify import Alert, Notifier, NtfySender, spoken_duration
from barkwatch.store import utc_now


def test_cooldown_applies_to_start_alerts_only():
    sent, clock = [], [0.0]
    config = NotifyConfig(app_url="https://dog.example/")
    notifier = Notifier(config, [sent.append], now=lambda: clock[0])
    for time in (0, 60, 400):
        clock[0] = time
        notifier.opened("abc", utc_now())
        notifier.closed("abc", 95, 3)
    notifier.close()
    assert [a.title.split()[1] for a in sent] == ["started", "ended", "ended", "started", "ended"]
    assert sent[1].message == "Lasted 1 min 35 s, 3 bursts of barking."
    assert sent[0].url == "https://dog.example/#abc"


def test_retries_network_errors_but_never_raises(monkeypatch):
    monkeypatch.setattr(notify, "RETRY_DELAYS", (0, 0))
    attempts = []

    def flaky(alert):
        attempts.append(alert)
        raise ConnectionError("offline")

    notifier = Notifier(NotifyConfig(), [flaky])
    notifier.capped("abc")
    notifier.close()
    assert len(attempts) == 3


def test_ntfy_request():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args): ...

    server = TCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    send = NtfySender(NotifyConfig(ntfy_topic="t", ntfy_server=url))
    send(Alert("Title", "Text", "https://dog.example/#abc", urgent=True))
    server.shutdown()
    server.server_close()
    (body,) = received
    assert body["topic"] == "t" and body["click"].endswith("#abc") and body["priority"] == 4


@pytest.mark.parametrize(
    "seconds, text",
    [(0.2, "1 s"), (59, "59 s"), (60, "1 min"), (95, "1 min 35 s"), (1197, "20 min")],
)
def test_spoken_duration(seconds, text):
    assert spoken_duration(seconds) == text
