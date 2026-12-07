import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class MailGatewayWahaController(http.Controller):
    """A minimal webhook endpoint for WAHA integration.

    WAHA providers differ on verification and payload. This endpoint is a
    lightweight entry point: it forwards the request JSON to the gateway
    service which should implement _receive_update.
    """

    @http.route(
        "/mail_gateway_waha/webhook",
        type="json",
        auth="none",
        csrf=False,
        methods=["POST", "GET"],
    )
    def webhook(self, **kwargs):
        try:
            # read JSON payload for POST, fallback to kwargs for GET
            payload = (
                request.jsonrequest
                if request.httprequest and request.httprequest.data
                else kwargs
            )
        except Exception:
            payload = kwargs

        _logger.debug("[mail_gateway_waha] webhook called payload=%s", payload)

        # Determine gateway id from query params or headers if provided
        gateway_id = (
            kwargs.get("gateway_id") or request.httprequest.args.get("gateway_id")
            if request.httprequest
            else None
        )
        if gateway_id:
            try:
                gateway = request.env["mail.gateway"].sudo().browse(int(gateway_id))
                service = request.env["mail.gateway.waha"].sudo()
                service._receive_update(gateway, payload)
            except Exception:
                _logger.exception(
                    "[mail_gateway_waha] error processing webhook for gateway %s",
                    gateway_id,
                )

        # Always return a simple success to the provider; implement specific
        # verification/response if WAHA requires it.
        return {"status": "ok"}
