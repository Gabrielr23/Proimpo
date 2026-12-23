# -*- coding: utf-8 -*-
from datetime import timedelta
from markupsafe import Markup, escape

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
    excluir_externos = fields.Boolean(
        string="Sin CT externos", default=True,
        help="Al agregar todos los CT de un tipo, deja por fuera los centros "
             "de trabajo externos (maquila), marcados en el campo 'CT externo'.")
    sin_fecha = fields.Boolean(
        string="Imprimir sin fecha ni turno",
        help="Las hojas salen con fecha y turno en blanco para escribirlos a "
             "mano. Una línea por máquina; ponga la cantidad en cada línea.")
    anio = fields.Selection(
        selection='_opciones_anio', string="Año",
        default=lambda self: str(fields.Date.context_today(self).year),
        help="Año que sale impreso en las hojas sin fecha: el actual o el siguiente.")
    cantidad_por_linea = fields.Integer(
        string="Cantidad a imprimir por línea", default=1,
        help="Cuántas hojas salen por cada línea al generar. Cada hoja tiene "
             "su propio número: ninguna se repite.")
    vista_previa = fields.Html(
        string="Así sale la hoja", compute='_compute_vista_previa', sanitize=False)
    production_ids = fields.Many2many(
        'mrp.production', string="Órdenes (WH/MO)",
        domain=[('state', 'not in', ('done', 'cancel'))],
        help="Opcional. Con órdenes escogidas, 'Traer órdenes del plan' trae "
             "solo sus operaciones.")
    linea_ids = fields.One2many('mrp.hoja.hora.imprimir.linea', 'wizard_id', string="Hojas")
    total_hojas = fields.Integer(string="Hojas a imprimir", compute='_compute_total')

    @api.model
    def _opciones_anio(self):
        anio = fields.Date.context_today(self).year
        return [(str(anio), str(anio)), (str(anio + 1), str(anio + 1))]

    @api.model
    def default_get(self, campos):
        """Abierto desde la lista Consecutivo por máquina (Acción → Imprimir
        hojas): trae las máquinas seleccionadas."""
        res = super().default_get(campos)
        ctx = self.env.context
        if ctx.get('active_model') == 'mrp.workcenter' and ctx.get('active_ids') and 'workcenter_ids' in campos:
            res['workcenter_ids'] = [(6, 0, ctx['active_ids'])]
        return res

    @api.depends('linea_ids.cantidad')
    def _compute_total(self):
        for wiz in self:
            wiz.total_hojas = sum(max(l.cantidad, 0) for l in wiz.linea_ids)

    @api.onchange('tipo_centro_trabajo')
    def _onchange_tipo(self):
        if self.tipo_centro_trabajo:
            dominio = [('tipo_centro_trabajo', '=', self.tipo_centro_trabajo)]
            Workcenter = self.env['mrp.workcenter']
            campo_externo = self._campo_externo()
            if self.excluir_externos and campo_externo:
                dominio.append((campo_externo, '=', False))
            self.workcenter_ids = self.workcenter_ids | Workcenter.search(dominio)
            self.tipo_centro_trabajo = False

    @api.model
    def _campo_externo(self):
        """Campo booleano que marca los CT externos (hecho con Studio en
        PROIMPO: x_studio_ct_externo). Sin el campo no se filtra."""
        campos = self.env['mrp.workcenter']._fields
        for nombre in ('x_studio_ct_externo', 'x_ct_externo', 'ct_externo'):
            if nombre in campos and campos[nombre].type == 'boolean':
                return nombre
        return False

    # ------------------------------------------------------------------
    # Vista previa: qué imprime Odoo y qué se escribe a mano
    # ------------------------------------------------------------------
    @api.depends('sin_fecha', 'linea_ids.production_id', 'linea_ids.fecha', 'linea_ids.turno')
    def _compute_vista_previa(self):
        for wiz in self:
            lineas = wiz.linea_ids
            con_op = len(lineas.filtered('production_id'))
            con_fecha = len(lineas.filtered('fecha'))
            total = len(lineas)

            def estado(n):
                if not total:
                    return 'mano'
                if n == total:
                    return 'odoo'
                return 'mano' if not n else 'mixto'

            fecha = 'mano' if wiz.sin_fecha else (estado(con_fecha) if total else 'odoo')
            op = estado(con_op)

            def celda(texto, como, ancho=''):
                estilos = {
                    'odoo': 'background:#d8ecd8;border:1px solid #6a9f6a;',
                    'mano': 'background:#fff;border:1px dashed #888;',
                    'mixto': 'background:repeating-linear-gradient(45deg,#d8ecd8 0 6px,#fff 6px 12px);border:1px solid #6a9f6a;',
                }
                marca = {'odoo': ' ✓', 'mano': ' ✍', 'mixto': ' ✓/✍'}[como]
                return Markup('<td style="%spadding:4px 6px;font-size:12px;%s">%s<b>%s</b></td>') % (
                    estilos[como], Markup('width:%s;' % ancho) if ancho else '', escape(texto), marca)

            filas = [
                [('Máquina', 'odoo', '40%'), ('Fecha', fecha, ''), ('Turno', fecha, ''), ('Hoja N.º + QR', 'odoo', '')],
                [('OP', op, ''), ('Producto', op, ''), ('A producir · Und/hora · Und/turno', op, '')],
                [('Empezó · Terminó', 'mano', ''), ('Cédula · Nombre', 'mano', ''), ('Operarios', 'mano', '')],
                [('Piezas buenas y averías por hora', 'mano', '')],
                [('Reverso: paradas con hora de inicio y fin · cajas · contador · firmas', 'mano', '')],
            ]
            html = Markup('<div style="max-width:640px">')
            for fila in filas:
                html += Markup('<table style="width:100%;border-collapse:separate;border-spacing:3px"><tr>')
                for texto, como, ancho in fila:
                    html += celda(texto, como, ancho)
                html += Markup('</tr></table>')
            html += Markup(
                '<p style="font-size:11px;color:#555;margin:4px 0 0">'
                '<span style="background:#d8ecd8;border:1px solid #6a9f6a;padding:0 6px">✓ lo imprime Odoo</span> '
                '<span style="border:1px dashed #888;padding:0 6px">✍ se escribe a mano</span> '
                '<span style="background:repeating-linear-gradient(45deg,#d8ecd8 0 6px,#fff 6px 12px);border:1px solid #6a9f6a;padding:0 6px">✓/✍ en unas hojas sí y en otras no</span>'
                '</p></div>')
            wiz.vista_previa = html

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
        if not self.sin_fecha and not self._turnos():
            raise UserError(_("Marque al menos un turno."))
        for wc in self.workcenter_ids:
            wc._hh_tipo()

    def _reabrir(self):
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new', 'name': _("Imprimir hojas hora a hora"),
        }

    def action_generar(self):
        """Una línea por CT, día y turno, sin OP (el plan no está al día).
        Sin fecha: una línea por CT. Cada línea imprime 'cantidad' hojas."""
        self.ensure_one()
        self._validar()
        self.linea_ids.unlink()
        cantidad = max(self.cantidad_por_linea, 1)
        lineas = []
        for wc in self.workcenter_ids.sorted('name'):
            if self.sin_fecha:
                lineas.append({'wizard_id': self.id, 'workcenter_id': wc.id, 'cantidad': cantidad})
                continue
            for dia in self._dias(wc):
                for turno in self._turnos():
                    lineas.append({'wizard_id': self.id, 'workcenter_id': wc.id,
                                   'fecha': dia, 'turno': turno, 'cantidad': cantidad})
        self.env['mrp.hoja.hora.imprimir.linea'].create(lineas)
        return self._reabrir()

    def action_traer_plan(self):
        """Pone la OP en las hojas según las operaciones planeadas en cada CT
        (fecha y hora de inicio planeadas). Si en un mismo CT, día y turno
        hay varias OP, sale una hoja por OP."""
        self.ensure_one()
        self._validar()
        if self.sin_fecha:
            raise UserError(_("Sin fecha no hay plan que traer: escoja la orden en cada línea."))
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
        if not self.total_hojas:
            raise UserError(_("No hay hojas para imprimir: use 'Generar hojas' primero."))
        if self.total_hojas > maximo:
            raise UserError(_(
                "Son %(n)s hojas y el máximo por impresión es %(max)s. Imprima "
                "por partes (menos CT o menos días) para no frenar Odoo.",
                n=self.total_hojas, max=maximo))
        Hoja = self.env['mrp.hoja.hora']
        lote = fields.Datetime.now().strftime('%Y%m%d-%H%M%S') + '-%s' % self.env.uid
        valores = []
        for linea in self.linea_ids.sorted(lambda l: (l.workcenter_id.name, l.fecha or fields.Date.today(), l.turno or '', l.id)):
            for _i in range(max(linea.cantidad, 0)):
                valores.append({
                    'name': linea.workcenter_id._hh_siguiente_consecutivo(),
                    'workcenter_id': linea.workcenter_id.id,
                    'tipo_centro_trabajo': linea.workcenter_id.tipo_centro_trabajo,
                    'fecha': linea.fecha, 'turno': linea.turno,
                    'anio': linea.fecha.year if linea.fecha else int(self.anio or fields.Date.today().year),
                    'production_id': linea.production_id.id,
                    'workorder_id': linea.workorder_id.id,
                    'lote': lote,
                })
        hojas = Hoja.create(valores)
        return self.env.ref('print_hora_hora.action_report_hoja_hora').report_action(hojas, config=False)


class MrpHojaHoraImprimirLinea(models.TransientModel):
    _name = 'mrp.hoja.hora.imprimir.linea'
    _description = "Hoja por imprimir"
    _order = 'workcenter_id, fecha, turno, id'

    wizard_id = fields.Many2one('mrp.hoja.hora.imprimir', required=True, ondelete='cascade')
    workcenter_id = fields.Many2one('mrp.workcenter', string="Centro de trabajo", required=True)
    fecha = fields.Date(string="Fecha", help="Vacía = se escribe a mano.")
    turno = fields.Selection(TURNOS, string="Turno", help="Vacío = se escribe a mano.")
    cantidad = fields.Integer(string="Cantidad a imprimir", default=1,
                              help="Hojas que salen de esta línea, cada una con su número.")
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
