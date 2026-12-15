"""Web push: alerts delivered by the app itself once it is on the home screen."""

from __future__ import annotations

import base64
import json
import logging
from typing import Any

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from .notify import Alert
from .store import Store

log = logging.getLogger(__name__)

STATE_KEY = "push_subscriptions"
GONE = (404, 410)


class WebPushSender:
    def __init__(self, store: Store, contact: str) -> None:
        self._store = store
        self._contact = contact
        self._key_path = store.data_dir / "push-key.pem"
        if self._key_path.exists():
            self._vapid = Vapid.from_file(str(self._key_path))
        else:
            self._vapid = Vapid()
            self._vapid.generate_keys()
            self._vapid.save_key(str(self._key_path))
            self._key_path.chmod(0o600)

    @property
    def public_key(self) -> str:
        point = self._vapid.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(point).rstrip(b"=").decode()

    def subscriptions(self) -> list[dict[str, Any]]:
        return json.loads(self._store.get_state(STATE_KEY) or "[]")

    def subscribe(self, subscription: dict[str, Any]) -> None:
        self._save([*self._without(subscription["endpoint"]), subscription])

    def unsubscribe(self, endpoint: str) -> None:
        self._save(self._without(endpoint))

    def _without(self, endpoint: str) -> list[dict[str, Any]]:
        return [s for s in self.subscriptions() if s["endpoint"] != endpoint]

    def _save(self, subscriptions: list[dict[str, Any]]) -> None:
        self._store.set_state(STATE_KEY, json.dumps(subscriptions))

    def __call__(self, alert: Alert) -> None:
        data = json.dumps({"title": alert.title, "message": alert.message, "url": alert.url})
        failed: Exception | None = None
        for subscription in self.subscriptions():
            try:
                webpush(
                    subscription,
                    data,
                    vapid_private_key=self._vapid,
                    vapid_claims={"sub": self._contact},
                    ttl=3600,
                    headers={"Urgency": "high" if alert.urgent else "normal"},
                    timeout=15,
                )
            except WebPushException as e:
                if e.response is not None and e.response.status_code in GONE:
                    self.unsubscribe(subscription["endpoint"])
                else:
                    failed = e
            except OSError as e:
                failed = e
        if failed:
            # Not retried: a retry would repeat the alert on phones that got it.
            log.error("push alert %r failed: %s", alert.title, failed)
