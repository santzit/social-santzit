"""Simple WAHA API client used by mail_gateway_waha.

This client is intentionally minimal: it wraps basic HTTP calls to a WAHA
provider and normalizes responses for the gateway service. Keep it small and
easy to mock in tests.
"""

import json
import logging

import requests

_logger = logging.getLogger(__name__)


class WahaAPI:
    def __init__(self, api_url: str, token: str | None = None, timeout: int = 10):
        self.api_url = api_url.rstrip("/") if api_url else api_url
        self.token = token
        self.timeout = timeout

    def _headers(self):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def send_text(self, to: str, body: str):
        """Send a text message to `to`. Returns message id on success.

        The method expects the provider to return a JSON object with
        `messages: [{id: ...}]` similar to Meta / other gateways. Tests and
        calling code should be prepared for different shapes.
        """
        url = f"{self.api_url}/sendText"
        payload = {"to": to, "text": {"body": body}}
        _logger.debug("WahaAPI.send_text %s %s", url, payload)
        resp = requests.post(
            url, headers=self._headers(), json=payload, timeout=self.timeout
        )
        resp.raise_for_status()
        try:
            data = resp.json()
        except json.JSONDecodeError:
            raise
        # Normalized shape: messages -> first id
        if (
            isinstance(data, dict)
            and data.get("messages")
            and isinstance(data.get("messages"), list)
        ):
            msg = data["messages"][0]
            return msg.get("id")
        # Fallback: if provider returns direct id
        if isinstance(data, dict) and data.get("id"):
            return data.get("id")
        return None

    def send_media(
        self,
        to: str,
        media_id: str,
        media_type: str = "image",
        filename: str | None = None,
    ):
        url = f"{self.api_url}/sendMedia"
        payload = {"to": to, "type": media_type, "media_id": media_id}
        if filename:
            payload["filename"] = filename
        _logger.debug("WahaAPI.send_media %s %s", url, payload)
        resp = requests.post(
            url, headers=self._headers(), json=payload, timeout=self.timeout
        )
        resp.raise_for_status()
        data = resp.json()
        if (
            isinstance(data, dict)
            and data.get("messages")
            and isinstance(data.get("messages"), list)
        ):
            return data["messages"][0].get("id")
        if isinstance(data, dict) and data.get("id"):
            return data.get("id")
        return None

    def session_status(self, session_name: str):
        url = f"{self.api_url}/sessions/{session_name}"
        resp = requests.get(url, headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def upload_media(
        self,
        filename: str,
        content: bytes,
        mimetype: str | None = None,
    ) -> str | None:
        """Upload raw media and return a media id.

        The provider is expected to return JSON containing an `id` field or
        a `media` object with an `id` key. Tests should mock this request.
        """
        url = f"{self.api_url}/media"
        files = {"file": (filename, content, mimetype or "application/octet-stream")}
        _logger.debug("WahaAPI.upload_media %s %s", url, filename)
        resp = requests.post(url, headers={}, files=files, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, dict) and data.get("id"):
            return data.get("id")
        if (
            isinstance(data, dict)
            and data.get("media")
            and isinstance(data.get("media"), dict)
        ):
            return data.get("media").get("id")
        return None
