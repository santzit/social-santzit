"""Simple WAHA API client used by mail_gateway_waha.

This client is intentionally minimal: it wraps only the endpoints that the
gateway needs (sessions, webhook configuration, and outbound sends). Keeping it
small makes it easy to mock during tests.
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
        self._session = requests.Session()

    def _headers(self):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["X-Api-Key"] = self.token
        return headers

    def _request(self, method, path, *, json_payload=None, params=None, headers=None):
        if not self.api_url:
            raise ValueError("WAHA API URL is not configured.")
        url = f"{self.api_url.rstrip('/')}/{path.lstrip('/')}"
        request_headers = self._headers()
        if headers:
            request_headers.update(headers)
        try:
            response = self._session.request(
                method,
                url,
                json=json_payload,
                params=params,
                headers=request_headers,
                timeout=self.timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise ValueError(f"WAHA API request failed: {exc}") from exc
        if not response.content:
            return {}
        try:
            return response.json()
        except json.JSONDecodeError as exc:
            raise ValueError("Unexpected WAHA API response") from exc

    def send_text(self, to: str, body: str):
        payload = {"to": to, "text": {"body": body}}
        _logger.debug("WahaAPI.send_text %s %s", self.api_url, payload)
        data = self._request("POST", "/sendText", json_payload=payload)
        if (
            isinstance(data, dict)
            and data.get("messages")
            and isinstance(data.get("messages"), list)
        ):
            msg = data["messages"][0]
            return msg.get("id")
        if isinstance(data, dict) and data.get("id"):
            return data.get("id")
        return None

    @staticmethod
    def normalize_message_id(message_id):
        if not message_id:
            return False
        return str(message_id)

    def send_media(
        self,
        to: str,
        media_id: str,
        media_type: str = "image",
        filename: str | None = None,
    ):
        payload = {"to": to, "type": media_type, "media_id": media_id}
        if filename:
            payload["filename"] = filename
        _logger.debug("WahaAPI.send_media %s %s", self.api_url, payload)
        data = self._request("POST", "/sendMedia", json_payload=payload)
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
        return self._request("GET", f"/sessions/{session_name}")

    def upload_media(
        self,
        filename: str,
        content: bytes,
        mimetype: str | None = None,
    ) -> str | None:
        url = f"{self.api_url}/media"
        files = {"file": (filename, content, mimetype or "application/octet-stream")}
        _logger.debug("WahaAPI.upload_media %s %s", url, filename)
        headers = {}
        if self.token:
            headers["X-Api-Key"] = self.token
        resp = self._session.post(url, headers=headers, files=files, timeout=self.timeout)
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

    def list_sessions(self):
        return self._request("GET", "/api/sessions", params={"all": "true"})

    def get_session(self, name):
        return self._request("GET", f"/api/sessions/{name}")

    def update_session(self, name, config):
        payload = {"name": name, "config": config}
        return self._request("PUT", f"/api/sessions/{name}", json_payload=payload)

    def create_session(self, name, config=None, start=True):
        payload = {"name": name, "start": start, "config": config or {}}
        return self._request("POST", "/api/sessions", json_payload=payload)

    def start_session(self, name):
        return self._request("POST", f"/api/sessions/{name}/start")
