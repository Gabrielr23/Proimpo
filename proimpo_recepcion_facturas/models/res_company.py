from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    pfr_activo = fields.Boolean('Cruzar facturas recibidas con la OC')
    pfr_tolerancia = fields.Float('Diferencia aceptada por factura', default=1000.0)
    pfr_causante_id = fields.Many2one('res.users', 'Quien causa', help='Recibe el aviso de las facturas listas.')
    pfr_excepciones_id = fields.Many2one(
        'res.users', 'Quien atiende excepciones',
        help='Recibe las facturas sin OC, de proveedor nuevo o sin XML. Si está vacío, las recibe quien causa.')
