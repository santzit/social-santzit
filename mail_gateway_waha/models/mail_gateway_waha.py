# WAHA gateway service (incoming webhook processing and helpers)
# Inspired by OCA/social mail_gateway_whatsapp implementation
import hashlib
import hmac
import logging
import mimetypes
import re
from datetime import datetime

import requests
from markupsafe import Markup

from odoo import models
from odoo.http import request
from odoo.tools import plaintext2html

_logger = logging.getLogger(__name__)

# Text formatting markers and helpers (inspired by OCA whatsapp)
WHATSAPP_MARKERS = {"*": "strong", "_": "em", "~": "s", "```": "code"}
HTML_TAGS = {
    "b": "*",
    "strong": "*",
    "i": "_",
    "em": "_",
    "s": "~",
    "del": "~",
    "code": "```",
}
MARKED_TEXT = r"(?<!\w){0}(\S(?:.*?\S)?){0}(?!\w)"
HTML_TAG = re.compile(r"(<a\b[^>]*>.*?</a>|<[^>]+>)", re.DOTALL)


class MailGatewayWahaService(models.AbstractModel):
    _name = "mail.gateway.waha"
    _inherit = "mail.gateway.abstract"
    _description = "WAHA Gateway services"

    def _set_webhook(self, gateway):
        """Mark webhook as pending. Real webhook configuration depends on WAHA API."""
        # Prefer module-specific field, fall back to generic integrated_webhook_state
        try:
            gateway.write({"waha_integrated_webhook_state": "pending"})
        except Exception:
            try:
                gateway.write({"integrated_webhook_state": "pending"})
            except Exception:
                _logger.exception(
                    "Failed to set webhook state on gateway %s", gateway.id
                )

    def _receive_get_update(self, bot_data, req, **kwargs):
        """Optional GET verification endpoint. Many providers send a hub.challenge
        during webhook registration. If the gateway is configured with a webhook
        secret, verify it and reply with the challenge string.
        """
        gateway = (
            self.env["mail.gateway"].sudo().browse(bot_data["id"])
            if bot_data.get("id")
            else None
        )
        secret = None
        if gateway:
            secret = getattr(gateway, "waha_security_key", None) or getattr(
                gateway, "security_key", None
            )
        # Verify token if provided
        if secret and kwargs.get("hub.verify_token") != secret:
            return None
        if kwargs.get("hub.challenge"):
            try:
                if gateway:
                    try:
                        gateway.write({"waha_integrated_webhook_state": "integrated"})
                    except Exception:
                        try:
                            gateway.write({"integrated_webhook_state": "integrated"})
                        except Exception:
                            _logger.exception(
                                "Failed to mark gateway integrated %s", gateway.id
                            )
                response = request.make_response(kwargs.get("hub.challenge"))
                response.status_code = 200
                return response
            except Exception:
                return None
        return None

    def _verify_update(self, bot_data, kwargs):
        """Verify webhook signature if a secret is configured on the gateway.

        This expects the provider to use x-hub-signature-256 with HMAC-SHA256
        like Meta's webhook. If no signature is present, return False.
        """
        signature = request.httprequest.headers.get("x-hub-signature-256")
        if not signature:
            return False
        hex_dig = hmac.new(
            bot_data["webhook_secret"].encode(),
            request.httprequest.data,
            hashlib.sha256,
        ).hexdigest()
        return f"sha256={hex_dig}" == signature

    def _get_channel_vals(self, gateway, token, update):
        """Extend default channel values with sender profile name if present."""
        result = super()._get_channel_vals(gateway, token, update)
        for contact in update.get("contacts", []):
            if contact.get("wa_id") == token:
                profile = contact.get("profile") or {}
                if profile.get("name"):
                    result["name"] = profile.get("name")
                break
        return result

    def _whatsapp_to_html(self, body):
        """Turn the text markers of an incoming body into HTML tags."""
        parts = HTML_TAG.split(plaintext2html(body))
        for index in range(0, len(parts), 2):
            for marker, tag in WHATSAPP_MARKERS.items():
                parts[index] = re.sub(
                    MARKED_TEXT.format(re.escape(marker)),
                    rf"<{tag}>\1</{tag}>",
                    parts[index],
                    flags=re.DOTALL,
                )
        return Markup("".join(parts))

    def _receive_update(self, gateway, update):
        """Process incoming WAHA webhook payloads and post messages.

        This follows the pattern used by OCA's whatsapp gateway to iterate
        entries and changes and handle messages and statuses.
        """
        if not update:
            return
        for entry in update.get("entry", []):
            for change in entry.get("changes", []):
                if change.get("field") != "messages":
                    continue
                value = change.get("value", {})
                for message in value.get("messages", []):
                    # Find or create the gateway channel for this sender
                    try:
                        chat = self._get_channel(
                            gateway, message.get("from"), value, force_create=True
                        )
                    except Exception:
                        _logger.exception("Error finding/creating channel")
                        continue
                    if not chat:
                        continue
                    try:
                        self._process_update(chat, message, value)
                    except Exception:
                        _logger.exception("Error processing incoming message")
                for status_info in value.get("statuses", []):
                    chat_id = gateway._get_channel_id(status_info.get("recipient_id"))
                    if status_info.get("status") != "failed" or not chat_id:
                        continue
                    self._process_update_status(chat_id, status_info)

    def _process_update(self, chat, message, value):
        """Process a single message payload and post it into the channel."""
        chat.ensure_one()
        body = ""
        attachments = []
        if message.get("text"):
            body = message.get("text", {}).get("body", "")

        # Handle common media types: image, audio, video, document, sticker
        for key in ["image", "audio", "video", "document", "sticker"]:
            if message.get(key):
                media = message.get(key)
                media_id = media.get("id")
                media_url = media.get("url")
                mime_type = None
                content = None
                if media_url:
                    try:
                        headers = {}
                        token = getattr(chat.gateway_id, "waha_token", None) or getattr(
                            chat.gateway_id, "token", None
                        )
                        if token:
                            headers["Authorization"] = f"Bearer {token}"
                        resp = requests.get(media_url, headers=headers, timeout=10)
                        resp.raise_for_status()
                        content = resp.content
                        mime_type = resp.headers.get("Content-Type")
                    except Exception:
                        _logger.exception("Failed to fetch media url")
                # Append caption if present
                body += media.get("caption", "") or ""
                if content:
                    ext = mimetypes.guess_extension(mime_type or "") or ""
                    name = f"{media_id or 'media'}{ext}"
                    attachments.append((name, content, {}))

        body = self._whatsapp_to_html(body) if body else Markup()

        if message.get("location"):
            body += Markup(
                '<a target="_blank" href="https://www.google.com/maps/search/?api=1&query=%s,%s">Location</a>'
            ) % (message["location"]["latitude"], message["location"]["longitude"])

        if len(body) > 0 or attachments:
            author = self._get_author(chat.gateway_id, value)
            if getattr(author, "_name", "") == "mail.guest":
                chat = chat.with_user(self.env.ref("base.public_user").id).with_context(
                    guest=author
                )
            new_message = chat.sudo().message_post(
                body=body,
                author_id=author and author._name == "res.partner" and author.id,
                gateway_type="waha",
                date=datetime.fromtimestamp(
                    int(message.get("timestamp", datetime.now().timestamp()))
                ),
                subtype_xmlid="mail.mt_comment",
                message_type="comment",
                attachments=attachments,
            )
            try:
                self._post_process_message(new_message, chat)
            except Exception:
                _logger.exception("_post_process_message failed")
            related_message_id = message.get("context", {}).get("id", False)
            if related_message_id:
                related_message = (
                    self.env["mail.notification"]
                    .search(
                        [
                            ("gateway_channel_id", "=", chat.id),
                            ("gateway_message_id", "=", related_message_id),
                        ]
                    )
                    .mail_message_id
                )
                if related_message:
                    new_message.parent_id = related_message.id

    def _process_update_status(self, chat_id, status_info):
        notification = (
            self.env["mail.notification"]
            .sudo()
            .search(
                [
                    ("gateway_message_id", "=", status_info.get("id")),
                    ("gateway_channel_id", "=", chat_id),
                ]
            )
        )
        if not notification:
            return
        errors = [
            f"[{error.get('code')}] {error.get('error_data', {}).get('details', '')}"
            for error in status_info.get("errors", [])
        ]
        notification.write(
            {
                "failure_type": "unknown",
                "notification_status": "exception",
                "failure_reason": "\n".join(errors),
            }
        )
        notification.mail_message_id._notify_message_notification_update()

    def _get_author(self, gateway, update):
        """Find or create an author (res.partner or mail.guest).

        Incoming WAHA payloads provide a `messages` array with the sender token.
        This helper matches existing gateway partner channels, partners, or creates
        mail.guest records when no partner exists.
        """
        author_id = None
        msgs = update.get("messages") or []
        if msgs:
            author_id = msgs[0].get("from")
        if author_id:
            gw_partner = (
                self.env["res.partner.gateway.channel"]
                .sudo()
                .search(
                    [
                        ("gateway_id", "=", gateway.id),
                        ("gateway_token", "=", str(author_id)),
                    ],
                    limit=1,
                )
            )
            if gw_partner:
                return gw_partner.partner_id
            partner = self.env["res.partner"].search(
                [("phone_sanitized", "=", "+" + str(author_id))], limit=1
            )
            if partner:
                self.env["res.partner.gateway.channel"].create(
                    {
                        "name": gateway.name,
                        "partner_id": partner.id,
                        "gateway_id": gateway.id,
                        "gateway_token": str(author_id),
                    }
                )
                return partner
            guest = self.env["mail.guest"].search(
                [
                    ("gateway_id", "=", gateway.id),
                    ("gateway_token", "=", str(author_id)),
                ],
                limit=1,
            )
            if guest:
                return guest
            author_vals = self._get_author_vals(gateway, author_id, update)
            if author_vals:
                return self.env["mail.guest"].sudo().create(author_vals)
        return False

    def _get_author_vals(self, gateway, author_id, update):
        for contact in update.get("contacts", []):
            if contact.get("wa_id") == author_id:
                return {
                    "name": contact.get("profile", {}).get("name", "Anonymous"),
                    "gateway_id": gateway.id,
                    "gateway_token": str(author_id),
                }

    def _get_proxies(self):
        # Hook for proxies if needed
        return {}
