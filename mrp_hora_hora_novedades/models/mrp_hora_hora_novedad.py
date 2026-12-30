# -*- coding: utf-8 -*-
from odoo import api, fields, models

TIPOS = [
    ('a', "A · Cambio de centro antes de iniciar"),
    ('b', "B · Iniciada sin piezas: operación reemplazada"),
    ('c', "C · Continuación en otra máquina"),
]


class MrpHoraHoraNovedad(models.Model):
    """Registro de cada cambio de máquina resuelto al cargar una hoja.
    Solo lo crea la API (sudo); los usuarios lo leen."""
    _name = 'mrp.hora.hora.novedad'
    _description = "Novedad hora a hora"
    _order = 'id desc'

    name = fields.Char(string="Novedad", readonly=True, default="/", copy=False)
    fecha = fields.Datetime(string="Fecha", default=fields.Datetime.now, readonly=True)
    usuario_id = fields.Many2one('res.users', string="Usuario", readonly=True,
                                 default=lambda self: self.env.user)
    tipo = fields.Selection(TIPOS, string="Caso", required=True, readonly=True)
    hoja_id = fields.Many2one('mrp.hoja.hora', string="Hoja", readonly=True, ondelete='set null')
    production_id = fields.Many2one('mrp.production', string="Orden de fabricación",
                                    readonly=True, ondelete='set null', index=True)
    workorder_origen_id = fields.Many2one('mrp.workorder', string="Operación anterior",
                                          readonly=True, ondelete='set null')
    workorder_nuevo_id = fields.Many2one('mrp.workorder', string="Operación donde se cargó",
                                         readonly=True, ondelete='set null')
    workcenter_origen_id = fields.Many2one('mrp.workcenter', string="Máquina anterior", readonly=True)
    workcenter_nuevo_id = fields.Many2one('mrp.workcenter', string="Máquina nueva", readonly=True)
    buenas_anteriores = fields.Float(string="Buenas en la máquina anterior", readonly=True)
    cantidad_llevada = fields.Float(string="Cantidad llevada", readonly=True,
                                    help="Lo que la operación nueva da por hecho.")
    pendiente = fields.Float(string="Pendiente en la máquina nueva", readonly=True)
    lineas_borradas = fields.Integer(string="Líneas vacías borradas", readonly=True)
    detalle_borradas = fields.Text(string="Líneas borradas (copia)", readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        Secuencia = self.env['ir.sequence'].sudo()
        for vals in vals_list:
            if vals.get('name', '/') == '/':
                vals['name'] = Secuencia.next_by_code('mrp.hora.hora.novedad') or '/'
        return super().create(vals_list)
