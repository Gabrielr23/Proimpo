# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.mrp_averias_execution.models.mrp_workcenter_tipo import opciones_tipo_ct

ESTADOS = [
    ('impresa', "Impresa"),
    ('escaneada', "Escaneada"),
    ('leida', "Leída"),
    ('revisada', "Revisada"),
    ('cargada', "Cargada"),
    ('anulada', "Anulada"),
]
TURNOS = [('1', "Turno 1"), ('2', "Turno 2"), ('3', "Turno 3")]


class MrpHojaHora(models.Model):
    """Una hoja hora a hora impresa: una máquina, un turno y una OP.

    El consecutivo nace al imprimir y no se repite. Un número que falta
    en la secuencia de una máquina es una hoja que no volvió a registro.
    El PDF no se guarda en Odoo (política de la empresa): en versiones
    siguientes la hoja escaneada queda como link de Drive.
    """
    _name = 'mrp.hoja.hora'
    _description = "Hoja hora a hora"
    _order = 'fecha desc, workcenter_id, turno, name'

    name = fields.Char(string="Hoja N.º", required=True, readonly=True, copy=False, index=True)
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string="Centro de trabajo", required=True,
        readonly=True, index=True, ondelete='restrict')
    tipo_centro_trabajo = fields.Selection(
        selection=opciones_tipo_ct, string="Tipo de CT", readonly=True)
    fecha = fields.Date(string="Fecha", readonly=True, index=True,
                        help="Vacía en las hojas de reserva.")
    turno = fields.Selection(TURNOS, string="Turno", readonly=True,
                             help="Vacío en las hojas de reserva.")
    production_id = fields.Many2one(
        'mrp.production', string="Orden (WH/MO)", readonly=True, ondelete='set null')
    workorder_id = fields.Many2one(
        'mrp.workorder', string="Operación", readonly=True, ondelete='set null')
    es_reserva = fields.Boolean(string="Reserva", readonly=True,
                                help="Hoja extra para cambios de OP o de máquina no planeados.")
    state = fields.Selection(ESTADOS, string="Estado", default='impresa', required=True,
                             index=True)
    impresiones = fields.Integer(string="Veces impresa", default=1, readonly=True)
    impresa_el = fields.Datetime(string="Impresa el", default=fields.Datetime.now, readonly=True)
    impresa_por = fields.Many2one('res.users', string="Impresa por",
                                  default=lambda self: self.env.user, readonly=True)
    lote = fields.Char(string="Lote de impresión", readonly=True,
                       help="Identifica las hojas que salieron en la misma impresión.")
    link_escaneo = fields.Char(string="Link del escaneo (Drive)")
    motivo_anulacion = fields.Char(string="Motivo de anulación")
    mapa_codigos = fields.Text(
        string="Códigos impresos", readonly=True, copy=False,
        help="Averías y paradas tal como salieron en la hoja (código, nombre "
             "y registro de Odoo), guardadas la primera vez que se imprime. "
             "La lectura con IA y la carga usan este mapa: si el catálogo "
             "cambia después, la hoja se sigue entendiendo igual.")

    _sql_constraints = [
        ('name_unico', 'unique(name)', "Ese número de hoja ya existe."),
    ]

    def action_reimprimir(self):
        """Reimprime con el MISMO consecutivo; el PDF dice COPIA."""
        if any(h.state == 'anulada' for h in self):
            raise UserError(_("Una hoja anulada no se reimprime: imprima una nueva."))
        for hoja in self:
            hoja.impresiones += 1
        return self.env.ref('print_hora_hora.action_report_hoja_hora').report_action(self, config=False)

    def action_anular(self):
        sin_motivo = self.filtered(lambda h: not h.motivo_anulacion)
        if sin_motivo:
            raise UserError(_(
                "Escriba el motivo de anulación en la hoja %s antes de anularla.",
                sin_motivo[0].name))
        self.write({'state': 'anulada'})

    @api.ondelete(at_uninstall=False)
    def _no_borrar_impresas(self):
        raise UserError(_(
            "Las hojas impresas no se borran: el consecutivo es el control de "
            "que todas vuelvan. Use Anular con un motivo."))
