# -*- coding: utf-8 -*-
from datetime import timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.mrp_averias_execution.models.mrp_workcenter_tipo import opciones_tipo_ct

from ..models.mrp_hoja_hora import TURNOS

MAX_HOJAS_DEFECTO = 60


class MrpHojaHoraImprimir(models.TransientModel):
    _name = 'mrp.hoja.hora.imprimir'
    _description = "Imprimir hojas hora a hora"

    tipo_centro_trabajo = fields.Selection(
        selection=opciones_tipo_ct, string="Agregar todos los CT del tipo",
        help="Agrega a la lista todos los centros de trabajo de ese tipo.")
    workcenter_ids = fields.Many2many(
        'mrp.workcenter', string="Centros de trabajo", required=True)
    fecha_desde = fields.Date(string="Desde", required=True,
                              default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    fecha_hasta = fields.Date(string="Hasta", required=True,
                              default=lambda self: fields.Date.context_today(self) + timedelta(days=1))
    turno_1 = fields.Boolean(string="Turno 1", default=True)
    turno_2 = fields.Boolean(string="Turno 2", default=True)
    turno_3 = fields.Boolean(string="Turno 3", default=True)
    excluir_domingos = fields.Boolean(string="Excluir domingos", default=True)
    excluir_festivos = fields.Boolean(
        string="Excluir festivos", default=True,
        help="Días marcados como ausencia general (festivo o cierre) en el "
             "calendario del centro de trabajo.")
    reservas_por_ct = fields.Integer(
        string="Hojas de reserva por CT", default=2,
        help="Hojas sin fecha ni turno, con su consecutivo, para cambios de "
             "OP o de máquina que no estaban planeados.")
    production_ids = fields.Many2many(
        'mrp.production', string="Órdenes (WH/MO)",
        domain=[('state', 'not in', ('done', 'cancel'))],
        help="Opcional. Con órdenes escogidas, 'Traer órdenes del plan' trae "
             "solo sus operaciones.")
    linea_ids = fields.One2many('mrp.hoja.hora.imprimir.linea', 'wizard_id', string="Hojas")
    total_hojas = fields.Integer(string="Hojas a imprimir", compute='_compute_total')

    @api.depends('linea_ids', 'reservas_por_ct', 'workcenter_ids')
    def _compute_total(self):
        for wiz in self:
            wiz.total_hojas = len(wiz.linea_ids) + max(wiz.reservas_por_ct, 0) * len(wiz.workcenter_ids)

    @api.onchange('tipo_centro_trabajo')
    def _onchange_tipo(self):
        if self.tipo_centro_trabajo:
            nuevos = self.env['mrp.workcenter'].search(
                [('tipo_centro_trabajo', '=', self.tipo_centro_trabajo)])
            self.workcenter_ids = self.workcenter_ids | nuevos
            self.tipo_centro_trabajo = False

    # ------------------------------------------------------------------
    def _turnos(self):
        return [t for t, marcado in (('1', self.turno_1), ('2', self.turno_2), ('3', self.turno_3)) if marcado]

    def _dias(self, wc):
        if self.fecha_hasta < self.fecha_desde:
            raise UserError(_("La fecha Hasta es anterior a Desde."))
        dia = self.fecha_desde
        while dia <= self.fecha_hasta:
            omitir = (self.excluir_domingos and dia.weekday() == 6) or \
                (self.excluir_festivos and wc._hh_es_festivo(dia))
            if not omitir:
                yield dia
            dia += timedelta(days=1)

    def _turno_de(self, wc, momento):
        """Turno (1/2/3) en que cae un datetime UTC, según el calendario."""
        if not momento:
            return False
        tz = pytz.timezone(wc.resource_calendar_id.tz or self.env.user.tz or 'America/Bogota')
        local = pytz.utc.localize(momento).astimezone(tz)
        hora = local.hour + local.minute / 60.0
        for numero, (ini, fin) in wc._hh_turnos().items():
            if (ini < fin and ini <= hora < fin) or (ini >= fin and (hora >= ini or hora < fin)):
                return str(numero)
        return False

    def _fecha_local(self, wc, momento):
        tz = pytz.timezone(wc.resource_calendar_id.tz or self.env.user.tz or 'America/Bogota')
        return pytz.utc.localize(momento).astimezone(tz).date()

    def _validar(self):
        if not self.workcenter_ids:
            raise UserError(_("Escoja al menos un centro de trabajo."))
        if not self._turnos():
            raise UserError(_("Marque al menos un turno."))
        for wc in self.workcenter_ids:
            wc._hh_tipo()

    def _reabrir(self):
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new', 'name': _("Imprimir hojas hora a hora"),
        }

    def action_generar(self):
        """Una hoja por CT, día y turno, sin OP (el plan no está al día)."""
        self.ensure_one()
        self._validar()
        self.linea_ids.unlink()
        lineas = []
        for wc in self.workcenter_ids.sorted('name'):
            for dia in self._dias(wc):
                for turno in self._turnos():
                    lineas.append({'wizard_id': self.id, 'workcenter_id': wc.id,
                                   'fecha': dia, 'turno': turno})
        self.env['mrp.hoja.hora.imprimir.linea'].create(lineas)
        return self._reabrir()

    def action_traer_plan(self):
        """Pone la OP en las hojas según las operaciones planeadas en cada CT
        (fecha y hora de inicio planeadas). Si en un mismo CT, día y turno
        hay varias OP, sale una hoja por OP."""
        self.ensure_one()
        self._validar()
        if not self.linea_ids:
            self.action_generar()
        dominio = [('workcenter_id', 'in', self.workcenter_ids.ids),
                   ('state', 'not in', ('done', 'cancel'))]
        if self.production_ids:
            dominio.append(('production_id', 'in', self.production_ids.ids))
        else:
            dominio += [('date_start', '!=', False),
                        ('date_start', '<=', fields.Datetime.to_datetime(self.fecha_hasta) + timedelta(days=1, hours=6)),
                        ('date_finished', '>=', fields.Datetime.to_datetime(self.fecha_desde))]
        Linea = self.env['mrp.hoja.hora.imprimir.linea']
        for wo in self.env['mrp.workorder'].search(dominio, order='date_start, id'):
            wc = wo.workcenter_id
            fecha = self._fecha_local(wc, wo.date_start) if wo.date_start else self.fecha_desde
            turno = self._turno_de(wc, wo.date_start) or self._turnos()[0]
            libres = self.linea_ids.filtered(
                lambda l: l.workcenter_id == wc and l.fecha == fecha and l.turno == turno)
            sin_op = libres.filtered(lambda l: not l.workorder_id)[:1]
            if sin_op:
                sin_op.write({'workorder_id': wo.id, 'production_id': wo.production_id.id})
            elif libres or self.production_ids:
                Linea.create({'wizard_id': self.id, 'workcenter_id': wc.id, 'fecha': fecha,
                              'turno': turno, 'workorder_id': wo.id,
                              'production_id': wo.production_id.id})
        return self._reabrir()

    def action_imprimir(self):
        self.ensure_one()
        self._validar()
        maximo = int(self.env['ir.config_parameter'].sudo().get_param(
            'print_hora_hora.max_hojas_por_impresion', MAX_HOJAS_DEFECTO))
        if not self.linea_ids and not self.reservas_por_ct:
            raise UserError(_("No hay hojas para imprimir: use 'Generar hojas' primero."))
        if self.total_hojas > maximo:
            raise UserError(_(
                "Son %(n)s hojas y el máximo por impresión es %(max)s. Imprima "
                "por partes (menos CT o menos días) para no frenar Odoo.",
                n=self.total_hojas, max=maximo))
        Hoja = self.env['mrp.hoja.hora']
        lote = fields.Datetime.now().strftime('%Y%m%d-%H%M%S') + '-%s' % self.env.uid
        valores = []
        for linea in self.linea_ids.sorted(lambda l: (l.workcenter_id.name, l.fecha, l.turno, l.id)):
            valores.append({
                'name': linea.workcenter_id._hh_siguiente_consecutivo(),
                'workcenter_id': linea.workcenter_id.id,
                'tipo_centro_trabajo': linea.workcenter_id.tipo_centro_trabajo,
                'fecha': linea.fecha, 'turno': linea.turno,
                'production_id': linea.production_id.id,
                'workorder_id': linea.workorder_id.id,
                'lote': lote,
            })
        for wc in self.workcenter_ids.sorted('name'):
            for _i in range(max(self.reservas_por_ct, 0)):
                valores.append({
                    'name': wc._hh_siguiente_consecutivo(),
                    'workcenter_id': wc.id,
                    'tipo_centro_trabajo': wc.tipo_centro_trabajo,
                    'es_reserva': True, 'lote': lote,
                })
        hojas = Hoja.create(valores)
        return self.env.ref('print_hora_hora.action_report_hoja_hora').report_action(hojas, config=False)


class MrpHojaHoraImprimirLinea(models.TransientModel):
    _name = 'mrp.hoja.hora.imprimir.linea'
    _description = "Hoja por imprimir"
    _order = 'workcenter_id, fecha, turno, id'

    wizard_id = fields.Many2one('mrp.hoja.hora.imprimir', required=True, ondelete='cascade')
    workcenter_id = fields.Many2one('mrp.workcenter', string="Centro de trabajo", required=True)
    fecha = fields.Date(string="Fecha", required=True)
    turno = fields.Selection(TURNOS, string="Turno", required=True)
    production_id = fields.Many2one(
        'mrp.production', string="Orden (WH/MO)",
        domain=[('state', 'not in', ('done', 'cancel'))])
    workorder_id = fields.Many2one(
        'mrp.workorder', string="Operación",
        domain="[('workcenter_id', '=', workcenter_id), ('state', 'not in', ('done', 'cancel'))]")

    @api.onchange('workorder_id')
    def _onchange_workorder(self):
        if self.workorder_id:
            self.production_id = self.workorder_id.production_id

    @api.onchange('production_id')
    def _onchange_production(self):
        if self.workorder_id and self.workorder_id.production_id != self.production_id:
            self.workorder_id = False
        if self.production_id and not self.workorder_id:
            ops = self.production_id.workorder_ids.filtered(
                lambda w: w.workcenter_id == self.workcenter_id and w.state not in ('done', 'cancel'))
            if len(ops) == 1:
                self.workorder_id = ops
