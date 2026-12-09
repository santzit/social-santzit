from odoo import fields, models


class MailMessage(models.Model):
    _inherit = "mail.message"

    waha_revoked = fields.Boolean("WAHA Revoked", copy=False)
