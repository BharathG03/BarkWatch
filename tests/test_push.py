import base64
import os

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from barkwatch.config import Config
from barkwatch.notify import Alert
from barkwatch.push import WebPushSender
from barkwatch.server import create_app
from barkwatch.store import Store


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def subscription(name):
    """What a phone sends, with a real key so the encryption really runs."""
    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    point = key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    keys = {"p256dh": b64(point), "auth": b64(os.urandom(16))}
    return {"endpoint": f"https://push.example/{name}", "keys": keys}


@pytest.fixture
def sender(tmp_path):
    return WebPushSender(Store(tmp_path), "mailto:test@example.com")


def test_sends_encrypted_and_forgets_dead_phones(sender, monkeypatch):
    calls = []

    class Response:
        reason = text = ""
        headers = {}

        def __init__(self, status_code):
            self.status_code = status_code

    def post(url, data, headers, **kwargs):
        calls.append((url, data, {k.lower(): v for k, v in headers.items()}))
        return Response(410 if url.endswith("gone") else 201)

    monkeypatch.setattr("requests.post", post)
    sender.subscribe(subscription("gone"))
    sender.subscribe(subscription("phone"))
    sender(Alert("Barking started", "Recording now.", urgent=True))
    assert [url[21:] for url, _, _ in calls] == ["gone", "phone"]
    _, data, headers = calls[1]
    assert b"Barking" not in data
    assert headers["authorization"].startswith("vapid") and headers["urgency"] == "high"
    assert [s["endpoint"][21:] for s in sender.subscriptions()] == ["phone"]


def test_key_survives_a_restart(sender, tmp_path):
    assert WebPushSender(Store(tmp_path), "mailto:a@example.com").public_key == sender.public_key


def test_subscribing_through_the_app(sender, tmp_path):
    app = create_app(Config(), Store(tmp_path), None, sender)
    client = TestClient(app, base_url="http://localhost", headers={"X-BarkWatch": "1"})
    assert len(client.get("/api/push").json()["key"]) == 87
    body = subscription("phone")
    for _ in range(2):  # subscribing twice must not double the alerts
        assert client.put("/api/push", json=body).status_code == 204
    assert len(sender.subscriptions()) == 1
    insecure = body | {"endpoint": "http://127.0.0.1/"}
    assert client.put("/api/push", json=insecure).status_code == 422
    assert client.request("DELETE", "/api/push", json=body).status_code == 204
    assert sender.subscriptions() == []
