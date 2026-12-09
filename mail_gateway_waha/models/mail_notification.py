from odoo import fields, models


class MailNotification(models.Model):
    _inherit = "mail.notification"

    waha_ack_status = fields.Char("WAHA Ack Status", copy=False)
