# -*- coding: utf-8 -*-
import re
from collections import Counter
from datetime import datetime, time

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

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
    # Hora extra: las columnas que sobran siguen con las horas de después
    # del turno, marcadas con + (15-12-2026).
    while len(etiquetas) < COLUMNAS:
        siguiente = int(actual) + 1
        etiquetas.append("+%s–%s" % (_hhmm(actual % 24), _hhmm(siguiente % 24)))
        actual = siguiente
    return etiquetas


class MrpWorkcenter(models.Model):
    _inherit = 'mrp.workcenter'

    hh_tipo_operacion = fields.Selection([
        ('automatica', "Automática"),
        ('semiautomatica', "Semiautomática"),
        ('manual', "Manual"),
    ], string="Tipo de operación", help="Automática: la máquina tiene contador y la hoja hora a hora imprime "
       "Contador al iniciar / al terminar. Semiautomática y manual: no se imprime.")
    hh_prefijo = fields.Char(
        string="Prefijo de la hoja hora a hora",
        help="Prefijo del consecutivo de las hojas de esta máquina, por "
             "ejemplo INY06 para INY06-A000142. Si se deja vacío se usa el "
             "código del centro de trabajo.")
    hh_sequence_id = fields.Many2one(
        'ir.sequence', string="Consecutivo de hojas", copy=False,
        readonly=True, ondelete='set null')
    hh_serie = fields.Char(
        string="Serie", default='A', copy=False, readonly=True,
        help="Letra del consecutivo: INY06-A000001 … INY06-A999999, luego "
             "INY06-B000001. Cambia sola.")
    hh_externo = fields.Boolean(
        string="CT externo (hoja)", compute='_compute_hh_externo', search='_search_hh_externo',
        help="Lee el campo 'CT externo' hecho con Studio, para filtrar la lista.")
    hh_turnos_texto = fields.Char(
        string="Turnos en la hoja", compute='_compute_hh_turnos_texto',
        help="Horas de los 3 turnos que se imprimen, leídas del calendario del CT.")

    def _compute_hh_externo(self):
        campo = self.env['mrp.hoja.hora.imprimir']._campo_externo()
        for wc in self:
            wc.hh_externo = bool(campo and wc[campo])

    def _search_hh_externo(self, operador, valor):
        campo = self.env['mrp.hoja.hora.imprimir']._campo_externo()
        if not campo:
            return [] if (operador == '=') != bool(valor) else [('id', '=', 0)]
        if (operador == '=') == bool(valor):
            return [(campo, '=', True)]
        return [(campo, '!=', True)]

    # ------------------------------------------------------------------
    # Consecutivo por máquina
    # ------------------------------------------------------------------
    @api.constrains('hh_prefijo')
    def _check_hh_prefijo_unico(self):
        for wc in self.filtered('hh_prefijo'):
            pref = wc.hh_prefijo.strip().upper()
            otro = self.search([('id', '!=', wc.id), ('hh_prefijo', '=ilike', pref)], limit=1)
            if otro:
                raise ValidationError(_(
                    "El prefijo %(p)s ya lo usa %(o)s. Cada máquina necesita su propio "
                    "prefijo para que los números de hoja no se repitan.", p=pref, o=otro.name))

    def _hh_prefijo_base(self):
        """Prefijo sin revisar repetidos: el escrito, o el código del CT, o
        uno armado con el nombre: iniciales de las palabras + el número final
        ("Impresora Digital Mimaki 2" -> IDM2, "Inyectora 10" -> INY10)."""
        self.ensure_one()
        base = (self.hh_prefijo or self.code or '').strip()
        if not base:
            palabras = re.findall(r'[A-Za-z0-9]+', self.name or '')
            numero = palabras[-1] if palabras and palabras[-1].isdigit() else ''
            letras = [w for w in palabras if not w.isdigit()]
            if len(letras) == 1:
                base = letras[0][:3] + numero
            else:
                base = ''.join(w[0] for w in letras[:4]) + numero
            base = base or 'CT%s' % self.id
        return base.upper()

    def _hh_prefijo(self):
        """Prefijo de la hoja. Debe ser único por máquina: si otra máquina
        ya usa el mismo (mismo código, o nombres que dan las mismas
        iniciales), se le agrega el id del CT (IDM-57) para que dos
        máquinas nunca generen el mismo número de hoja."""
        self.ensure_one()
        base = self._hh_prefijo_base()
        if self.hh_prefijo:
            return base
        otros = self.search([('id', '!=', self.id)])
        if any(o._hh_prefijo_base() == base for o in otros):
            base = '%s%s' % (base, self.id)
        return base

    def _hh_prefijo_secuencia(self):
        self.ensure_one()
        return '%s-%s' % (self._hh_prefijo(), (self.hh_serie or 'A').upper())

    def _hh_siguiente_consecutivo(self):
        """Siguiente número de hoja de la máquina: INY06-A000001.
        Cada número sale una sola vez (no hay reimpresión). Al pasar de
        999999 la serie avanza a la letra siguiente y vuelve a 000001."""
        self.ensure_one()
        wc = self.sudo()
        if not wc.hh_prefijo:
            # El prefijo armado se guarda en la máquina la primera vez: queda
            # fijo y se puede cambiar en Consecutivo por máquina (23-12-2026).
            wc.hh_prefijo = wc._hh_prefijo()
        if not wc.hh_serie:
            wc.hh_serie = 'A'
        if not wc.hh_sequence_id:
            wc.hh_sequence_id = self.env['ir.sequence'].sudo().create({
                'name': _("Hoja hora a hora %s", wc.name),
                'code': 'mrp.hoja.hora.%s' % wc.id,
                'prefix': wc._hh_prefijo_secuencia(),
                'padding': 6,
                'number_increment': 1,
                'implementation': 'no_gap',
                'company_id': False,
            })
        secuencia = wc.hh_sequence_id
        if secuencia.number_next_actual > 999999:
            siguiente = chr(ord(wc.hh_serie.upper()) + 1)
            if siguiente > 'Z':
                raise UserError(_("La máquina %s agotó las series A–Z.", wc.name))
            wc.hh_serie = siguiente
            secuencia.number_next_actual = 1
        if secuencia.prefix != wc._hh_prefijo_secuencia() or secuencia.padding != 6:
            # Secuencias creadas por versiones anteriores (INY06-000013).
            secuencia.write({'prefix': wc._hh_prefijo_secuencia(), 'padding': 6})
        # Un número que ya existe (prefijo repetido en otra máquina, o
        # secuencia reiniciada en una copia de la base) se salta.
        Hoja = self.env['mrp.hoja.hora'].sudo()
        for _intento in range(1000):
            numero = secuencia.next_by_id()
            if not Hoja.with_context(active_test=False).search_count([('name', '=', numero)]):
                return numero
        raise UserError(_(
            "No se pudo generar un número de hoja libre para %(m)s (prefijo %(p)s). "
            "Revise el prefijo en Consecutivo por máquina.", m=wc.name, p=wc._hh_prefijo()))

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

        Lee las líneas VIGENTES del calendario (date_from / date_to) cuyo
        nombre trae "Turno N" (patrón "{Día} Turno N" de PROIMPO; el
        day_period no sirve). Toma el horario MÁS COMÚN de la semana (no el
        mínimo ni el máximo: un sábado distinto o una línea vieja no
        cambian la hoja). Un turno que cruza la medianoche viene partido en
        dos líneas (…–24 y 0–…): se juntan. Un turno sin líneas, o con un
        resultado raro (0 h o más de 12 h), sale del parámetro de turnos
        por defecto.
        """
        self.ensure_one()
        turnos = dict(self._hh_turnos_defecto())
        calendario = self.resource_calendar_id
        if not calendario:
            return turnos
        hoy = fields.Date.context_today(self)
        por_turno = {}
        for linea in calendario.attendance_ids:
            if getattr(linea, 'display_type', False):
                continue
            desde = getattr(linea, 'date_from', False)
            hasta = getattr(linea, 'date_to', False)
            if (desde and desde > hoy) or (hasta and hasta < hoy):
                continue
            m = re.search(r'turno\s*(\d)', linea.name or '', re.IGNORECASE)
            if not m:
                continue
            por_turno.setdefault(int(m.group(1)), []).append(
                (round(linea.hour_from, 2), round(linea.hour_to, 2)))

        def mas_comun(valores):
            return Counter(valores).most_common(1)[0][0]

        for numero, tramos in por_turno.items():
            if numero not in (1, 2, 3):
                continue
            inicios = [t[0] for t in tramos if t[0] > 0.01] or [t[0] for t in tramos]
            inicio = mas_comun(inicios)
            fin = mas_comun([t[1] for t in tramos if t[0] == inicio])
            if fin >= 23.99:
                madrugada = [t[1] for t in tramos if t[0] <= 0.01 and t[1] < 23.99]
                fin = mas_comun(madrugada) if madrugada else 0.0
            horas = (fin - inicio) % 24
            if 0 < horas <= 12:
                turnos[numero] = (inicio, fin)
        return turnos

    @api.depends('resource_calendar_id')
    def _compute_hh_turnos_texto(self):
        for wc in self:
            turnos = wc._hh_turnos()
            wc.hh_turnos_texto = " · ".join(
                "T%s %s–%s" % (n, _hhmm(turnos[n][0]), _hhmm(turnos[n][1])) for n in (1, 2, 3))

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
                wc.hh_sequence_id.sudo().prefix = wc._hh_prefijo_secuencia()
        return res
