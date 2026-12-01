# -*- coding: utf-8 -*-
import re
from datetime import datetime, time

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Turnos por defecto (horas decimales) cuando el calendario del CT no
# tiene líneas con "Turno1/2/3" en el nombre. Se pueden cambiar en el
# parámetro print_hora_hora.turnos_defecto ("6-13,13-21.5,21.5-6").
TURNOS_DEFECTO = "6-13,13-21.5,21.5-6"
COLUMNAS = 9


def _hhmm(valor):
    valor = valor % 24
    horas = int(valor)
    minutos = int(round((valor - horas) * 60))
    if minutos == 60:
        horas, minutos = (horas + 1) % 24, 0
    return "%02d:%02d" % (horas, minutos) if minutos else "%02d" % horas


def rangos_horas(inicio, fin):
    """Etiquetas de las columnas de un turno: '06–07', ..., '21–21:30'.
    Cruza la medianoche si fin <= inicio."""
    if fin <= inicio:
        fin += 24
    etiquetas = []
    actual = inicio
    while actual < fin - 1e-6 and len(etiquetas) < COLUMNAS:
        siguiente = min(int(actual) + 1, fin)
        etiquetas.append("%s–%s" % (_hhmm(actual), _hhmm(siguiente)))
        actual = siguiente
    while len(etiquetas) < COLUMNAS:
        etiquetas.append("—")
    return etiquetas


class MrpWorkcenter(models.Model):
    _inherit = 'mrp.workcenter'

    hh_prefijo = fields.Char(
        string="Prefijo de la hoja hora a hora",
        help="Prefijo del consecutivo de las hojas de esta máquina, por "
             "ejemplo INY06 para INY06-000142. Si se deja vacío se usa el "
             "código del centro de trabajo.")
    hh_sequence_id = fields.Many2one(
        'ir.sequence', string="Consecutivo de hojas", copy=False,
        readonly=True, ondelete='set null')

    # ------------------------------------------------------------------
    # Consecutivo por máquina
    # ------------------------------------------------------------------
    def _hh_prefijo(self):
        self.ensure_one()
        base = (self.hh_prefijo or self.code or '').strip()
        if not base:
            base = re.sub(r'[^A-Za-z0-9]', '', self.name or '')[:8] or 'CT%s' % self.id
        return base.upper()

    def _hh_siguiente_consecutivo(self):
        self.ensure_one()
        wc = self.sudo()
        if not wc.hh_sequence_id:
            wc.hh_sequence_id = self.env['ir.sequence'].sudo().create({
                'name': _("Hoja hora a hora %s", wc.name),
                'code': 'mrp.hoja.hora.%s' % wc.id,
                'prefix': '%s-' % wc._hh_prefijo(),
                'padding': 6,
                'number_increment': 1,
                'implementation': 'no_gap',
                'company_id': False,
            })
        return wc.hh_sequence_id.next_by_id()

    # ------------------------------------------------------------------
    # Turnos desde el calendario del CT
    # ------------------------------------------------------------------
    @api.model
    def _hh_turnos_defecto(self):
        texto = self.env['ir.config_parameter'].sudo().get_param(
            'print_hora_hora.turnos_defecto', TURNOS_DEFECTO)
        turnos = {}
        try:
            for i, parte in enumerate(texto.split(','), start=1):
                ini, fin = parte.split('-')
                turnos[i] = (float(ini), float(fin))
        except (ValueError, AttributeError):
            for i, parte in enumerate(TURNOS_DEFECTO.split(','), start=1):
                ini, fin = parte.split('-')
                turnos[i] = (float(ini), float(fin))
        return turnos

    def _hh_turnos(self):
        """{1: (inicio, fin), 2: ..., 3: ...} en horas decimales.

        Lee las líneas del calendario cuyo nombre trae "Turno N" (patrón
        "{Día} TurnoN" de PROIMPO; el day_period no sirve en calendarios
        de 3 turnos). Un turno que cruza la medianoche viene partido en
        dos líneas (…–24 y 0–…): se juntan. Lo que falte sale del
        parámetro de turnos por defecto.
        """
        self.ensure_one()
        turnos = dict(self._hh_turnos_defecto())
        calendario = self.resource_calendar_id
        if not calendario:
            return turnos
        por_turno = {}
        for linea in calendario.attendance_ids:
            m = re.search(r'turno\s*(\d)', linea.name or '', re.IGNORECASE)
            if not m or getattr(linea, 'display_type', False):
                continue
            por_turno.setdefault(int(m.group(1)), []).append(
                (linea.hour_from, linea.hour_to))
        for numero, tramos in por_turno.items():
            if numero not in (1, 2, 3):
                continue
            hasta_medianoche = [t for t in tramos if t[1] >= 23.99 and t[0] > 0]
            desde_medianoche = [t for t in tramos if t[0] <= 0.01 and t[1] < 23.99]
            if hasta_medianoche and desde_medianoche:
                inicio = min(t[0] for t in hasta_medianoche)
                fin = max(t[1] for t in desde_medianoche)
            else:
                inicio = min(t[0] for t in tramos)
                fin = max(t[1] for t in tramos)
            turnos[numero] = (inicio, fin)
        return turnos

    def _hh_filas_horas(self):
        self.ensure_one()
        turnos = self._hh_turnos()
        return [("Turno %s" % n, rangos_horas(*turnos[n])) for n in (1, 2, 3)]

    def _hh_es_festivo(self, fecha):
        """Día festivo o de cierre: ausencia global (sin recurso) del
        calendario del CT o de todos los calendarios que cubre el mediodía
        local de esa fecha (así un festivo no se pasa al día vecino por la
        zona horaria)."""
        self.ensure_one()
        tz = pytz.timezone(self.resource_calendar_id.tz or self.env.user.tz or 'America/Bogota')
        mediodia = tz.localize(datetime.combine(fecha, time(12, 0))).astimezone(pytz.utc).replace(tzinfo=None)
        dominio = [
            ('resource_id', '=', False),
            ('date_from', '<=', mediodia),
            ('date_to', '>=', mediodia),
        ]
        if self.resource_calendar_id:
            dominio.append(('calendar_id', 'in', [self.resource_calendar_id.id, False]))
        return bool(self.env['resource.calendar.leaves'].sudo().search_count(dominio))

    def _hh_tipo(self):
        self.ensure_one()
        if not self.tipo_centro_trabajo:
            raise UserError(_(
                "El centro de trabajo %s no tiene tipo (Inyectoras, CID, "
                "Empaque…). Revise sus etiquetas: sin tipo no se sabe qué "
                "averías y paradas imprimir.", self.name))
        return self.tipo_centro_trabajo

    def write(self, vals):
        res = super().write(vals)
        if 'hh_prefijo' in vals or 'code' in vals:
            for wc in self.filtered('hh_sequence_id'):
                wc.hh_sequence_id.sudo().prefix = '%s-' % wc._hh_prefijo()
        return res
