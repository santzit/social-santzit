import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class MailGatewayWahaController(http.Controller):
    """Expose the WAHA webhook and validate the signature before dispatch."""

    @http.route(
        "/mail_gateway_waha/webhook",
        type="json",
        auth="none",
        csrf=False,
        methods=["POST"],
    )
    def webhook(self, **kwargs):
        try:
            payload = (
                request.jsonrequest
                if request.httprequest and request.httprequest.data
                else kwargs
            )
        except Exception:
            payload = kwargs

        _logger.debug("[mail_gateway_waha] webhook called payload=%s", payload)
        gateway_id = None
        if request.httprequest:
            gateway_id = kwargs.get("gateway_id") or request.httprequest.args.get(
                "gateway_id"
            )
        if not gateway_id:
            _logger.warning("[mail_gateway_waha] missing gateway identifier")
            return {"status": "ok"}

        try:
            gateway = request.env["mail.gateway"].sudo().browse(int(gateway_id))
        except ValueError:
            _logger.warning("[mail_gateway_waha] invalid gateway_id %s", gateway_id)
            return {"status": "ok"}
        if not gateway:
            _logger.warning("[mail_gateway_waha] gateway %s not found", gateway_id)
            return {"status": "ok"}

        service = request.env["mail.gateway.waha"].sudo()
        bot_data = gateway._get_gateway_data()
        bot_data["webhook_secret"] = gateway.waha_security_key or bot_data.get(
            "webhook_secret"
        )
        if not bot_data.get("webhook_secret"):
            _logger.warning(
                "[mail_gateway_waha] missing webhook secret for gateway %s",
                gateway_id,
            )
            return {"status": "ok"}

        dispatcher = (
            service.with_user(bot_data["webhook_user_id"])
            .with_company(bot_data["company_id"])
            .with_context(no_gateway_notification=True)
        )
        if not dispatcher._verify_update(bot_data, payload):
            _logger.warning(
                "[mail_gateway_waha] invalid signature on gateway %s", gateway_id
            )
            return {"status": "invalid signature"}

        try:
            dispatcher._receive_update(gateway, payload)
        except Exception:
            _logger.exception(
                "[mail_gateway_waha] error processing webhook for gateway %s",
                gateway_id,
            )
        return {"status": "ok"}
