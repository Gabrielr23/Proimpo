from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    website_hide_out_of_stock_products = fields.Boolean(
        related='website_id.hide_out_of_stock_products',
        readonly=False,
    )
