from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    pfr_activo = fields.Boolean('Cruzar facturas recibidas con la OC')
    pfr_tolerancia = fields.Float('Diferencia aceptada por factura', default=1000.0)
    pfr_causante_id = fields.Many2one('res.users', 'Quien causa', help='Recibe el aviso de las facturas listas.')
    pfr_almacen_ids = fields.Many2many(
        'res.users', 'pfr_company_almacen_rel', 'company_id', 'user_id', 'Quienes reciben en almacén',
        help='Todos reciben el aviso cuando llega una factura sin entrada. Se cierra cuando cualquiera la registra.')
    pfr_ceco_modo = fields.Selection(
        [('avisar', 'Avisar en la OC'), ('bloquear', 'No dejar confirmar la OC'), ('no', 'No revisar')],
        'Centro de costo que no corresponde', default='avisar', required=True,
        help='Compara los dos primeros dígitos de la cuenta (51, 52, 72 o 73) con los del centro de costo de cada línea de la OC.')
    pfr_excepciones_id = fields.Many2one(
        'res.users', 'Quien atiende excepciones',
        help='Recibe las facturas sin OC, de proveedor nuevo o sin XML. Si está vacío, las recibe quien causa.')
