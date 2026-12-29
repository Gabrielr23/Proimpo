# -*- coding: utf-8 -*-
"""Pestaña Horizontal (pantallas de planta), 18.0.1.4.1.

Una tarjeta por máquina del área con la orden de trabajo EN PROCESO: OP,
producto, pendientes, buenas y averías (del Seguimiento de tiempo, suma de
x_studio_cantidad / x_studio_averias), turnos previstos frente a hechos,
último registro, fecha de entrega, FDA, proceso anterior y relación OP
padre / hijas.

Decisiones de la usuaria (23-12-2026):
* Fuente: Seguimiento de tiempo (cargado por registro o por la API de las
  hojas) y mrp_averias_execution. No se usa el inventario: lo disponible
  para la operación siguiente es lo FÍSICO = buenas registradas (las OP se
  cierran por lo pedido aunque se hagan más).
* Parciales (WH/MO/48871-001, -002…) se suman por OP.
* Regla de hijas mientras las LdM no tengan "Consumido en operación": todas
  las hijas se necesitan para la ÚLTIMA operación de la OP padre; las
  anteriores no esperan hijas.
* Refresco de la pantalla cada 5 min (lo maneja el cliente).

1.4.1 (23-12-2026, revisión en test):
* Solo consulta: la pantalla no abre órdenes.
* Solo CT con etiqueta de plástico (parámetro mrp_oee_report.floor_tags,
  por defecto "UNPlastico,Plastico"); externos fuera.
* Una tarjeta por máquina: la OT con el registro más reciente. Las demás en
  proceso salen como "También abiertas". En CT con etiqueta de
  mrp_oee_report.parallel_tags (Terminado & Empaque) una tarjeta por OT.
* OT dormida = sin registro (ni inicio) en más de N días (parámetro
  mrp_oee_report.floor_dormant_days, 10): no tiene tarjeta, va a la lista
  "Dormidas" del área para que no se pierda de vista.
* OEE de la OT con la misma fórmula del tablero (mrp.oee.line).
* Estado de la OP, origen, cliente, ciclo meta, meta por hora y por turno.
* Mantenimiento correctivo abierto del CT y parada en curso (última línea
  cargada = parada).

Todo se lee con SQL agregado (las 1.715 OT abiertas de test tardan 1,5 s por
ORM; acá solo se leen las OT en proceso del área). Columnas de Studio y de
otros módulos se detectan antes de usarlas.
"""
import logging
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta

import pytz

from odoo import api, fields, models

from .oee_sql import column_exists, table_exists

_logger = logging.getLogger(__name__)

AREAS = [
    ('inyectoras', 'Inyección'),
    ('impresion', 'Impresión'),
    ('sopladoras', 'Soplado'),
    ('sellado', 'Sellado'),
    ('terminado & empaque', 'Terminado & Empaque'),
    ('cid', 'CID'),
]
# Si el CT no tiene tipo (mrp_averias_execution ausente), se busca por etiqueta.
AREA_TAGS = {
    'inyectoras': 'Inyectoras', 'impresion': 'Impresión', 'sopladoras': 'Sopladoras',
    'sellado': 'Sellado', 'terminado & empaque': 'Terminado & Empaque', 'cid': 'CID',
}
STALE_HOURS = 9          # sin registro más de un turno: dato viejo
MO_STATE = {'draft': 'Borrador', 'confirmed': 'Confirmada', 'progress': 'En progreso',
            'to_close': 'Por cerrar', 'done': 'Hecha', 'cancel': 'Cancelada'}
RUNNING_TYPES = ('productive', 'performance', 'quality')
PARTIAL_RE = re.compile(r'-\d{3}$')
TURN_RE = re.compile(r'Turno ?([0-9]+)', re.I)


def _natural_key(name):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', name or '')]


def _base(name):
    return PARTIAL_RE.sub('', name or '')


class MrpOeeFloor(models.AbstractModel):
    _name = 'mrp.oee.floor'
    _description = 'Tablero de piso: pestaña Horizontal (datos)'

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def _tz(self):
        return pytz.timezone(self.env.user.tz or 'America/Bogota')

    def _local(self, dt):
        if not dt:
            return None
        return pytz.utc.localize(dt).astimezone(self._tz())

    def _fmt_dt(self, dt, with_time=True):
        loc = self._local(dt)
        if not loc:
            return ''
        return loc.strftime('%d/%m %H:%M' if with_time else '%d/%m')

    def _ago(self, dt):
        if not dt:
            return None
        h = (fields.Datetime.now() - dt).total_seconds() / 3600.0
        if h < 1:
            return 'hace %d min' % max(int(h * 60), 0)
        if h < 48:
            return 'hace %d h' % int(h)
        return 'hace %d días' % int(h / 24)

    def _cols(self):
        cr = self.env.cr
        return {
            'qty': column_exists(cr, 'mrp_workcenter_productivity', 'x_studio_cantidad'),
            'av': column_exists(cr, 'mrp_workcenter_productivity', 'x_studio_averias'),
            'shift': column_exists(cr, 'mrp_workcenter_productivity', 'shift_name'),
            'ciclo': column_exists(cr, 'mrp_workorder', 'ciclo_meta'),
            'entrega': column_exists(cr, 'mrp_production', 'x_studio_fecha_entrega'),
            'despacho': column_exists(cr, 'mrp_production', 'x_studio_fecha_despacho'),
            'fda': column_exists(cr, 'mrp_production', 'x_studio_fda_link'),
            'ov': column_exists(cr, 'mrp_production', 'x_studio_orden_venta'),
            'cliente': column_exists(cr, 'mrp_production', 'x_studio_cliente'),
            'tipo': column_exists(cr, 'mrp_workcenter', 'tipo_centro_trabajo'),
            'externo': column_exists(cr, 'mrp_workcenter', 'x_studio_ct_externo'),
            'auth': column_exists(cr, 'mrp_workcenter_productivity_loss', 'oee_authorized_stop'),
        }

    # ------------------------------------------------------------------
    # Fechas: despachar a más tardar (común a todas las pantallas, 1.5.0)
    # ------------------------------------------------------------------
    def _due_dates(self, mo_ids, cols):
        """{mo_id: {'max', 'prev', 'desp'}}.
        max  = Fecha Entrega de la OP (la de la OV). Decisión 29-12: la UN la pone
               ya restando los días de envío, así que es "despachar a más tardar".
        prev = fecha límite de la OP, se muestra como "Prevista" si no hay max.
        desp = Fecha Despacho del plan (acción automática de PROIMPO)."""
        out = {}
        if not mo_ids:
            return out
        sel = ['id', 'date_deadline',
               'x_studio_fecha_entrega' if cols['entrega'] else 'NULL',
               'x_studio_fecha_despacho' if cols['despacho'] else 'NULL']
        self.env.cr.execute('SELECT %s FROM mrp_production WHERE id = ANY(%%s)' % ', '.join(sel),
                            (list(mo_ids),))
        for mid, dl, ent, desp in self.env.cr.fetchall():
            out[mid] = {'max': ent, 'prev': dl, 'desp': desp}
        return out

    def _due_info(self, due, now):
        """Texto, tipo y días de la fecha de despacho de una OP.
        kind: max (prometida) | prev (prevista) | none."""
        due = due or {}
        dt, kind = due.get('max'), 'max'
        if not dt:
            dt, kind = due.get('prev'), 'prev'
        if not dt:
            return {'kind': 'none', 'txt': 'Sin fecha de entrega', 'days': None, 'date': None,
                    'late': False, 'risk': False, 'when': '', 'dtxt': ''}
        today = self._local(now).date()
        days = (self._local(dt).date() - today).days
        if days < 0:
            when = 'vencido hace %d día%s' % (-days, 's' if days < -1 else '')
        elif days == 0:
            when = 'hoy'
        else:
            when = 'en %d día%s' % (days, 's' if days > 1 else '')
        dtxt = self._fmt_dt(dt, with_time=False)
        if kind == 'max':
            txt = 'Despachar a más tardar %s · %s' % (dtxt, when)
        else:
            txt = 'Prevista %s · %s (sin fecha prometida)' % (dtxt, when)
        desp = due.get('desp')
        risk = bool(kind == 'max' and desp and days >= 0
                    and self._local(desp).date() > self._local(dt).date())
        return {'kind': kind, 'txt': txt, 'days': days, 'date': dt, 'late': days < 0,
                'risk': risk, 'when': when, 'dtxt': dtxt,
                'desp_txt': self._fmt_dt(desp, with_time=False) if desp else ''}

    def _product_name(self, product):
        name = product.name or ''
        if product.product_template_attribute_value_ids:
            name += ' · ' + ', '.join(product.product_template_attribute_value_ids.mapped('name'))
        return name

    # ------------------------------------------------------------------
    # Centros de trabajo del área
    # ------------------------------------------------------------------
    def _param_list(self, key, default):
        val = self.env['ir.config_parameter'].sudo().get_param(key, default) or ''
        return [v.strip() for v in val.split(',') if v.strip()]

    def _tag_wc_ids(self, names):
        """CT con alguna de esas etiquetas (None si ninguna etiqueta existe)."""
        if not names:
            return None
        tags = self.env['mrp.workcenter.tag'].search([('name', 'in', names)])
        if not tags:
            return None
        return set(self.env['mrp.workcenter'].with_context(active_test=False).search(
            [('tag_ids', 'in', tags.ids)]).ids)

    def _area_workcenters(self, cols):
        """{area: [(id, nombre, calendar_id), …]} sin externos y solo con la
        etiqueta de plástico, en orden natural."""
        cr = self.env.cr
        out = {a: [] for a, _l in AREAS}
        ext = ' AND NOT COALESCE(wc.x_studio_ct_externo, false)' if cols['externo'] else ''
        if cols['tipo']:
            cr.execute("""
                SELECT wc.id, wc.name, wc.resource_calendar_id, wc.tipo_centro_trabajo
                  FROM mrp_workcenter wc
                 WHERE wc.active AND wc.tipo_centro_trabajo IS NOT NULL%s""" % ext)
            for wid, name, cal, tipo in cr.fetchall():
                if tipo in out:
                    out[tipo].append((wid, name, cal))
        missing = [a for a, lst in out.items() if not lst]
        if missing:
            tags = self.env['mrp.workcenter.tag'].search(
                [('name', 'in', [AREA_TAGS[a] for a in missing])])
            for tag in tags:
                area = next((a for a in missing if AREA_TAGS[a] == tag.name), None)
                found = self.env['mrp.workcenter'].search([('tag_ids', 'in', tag.ids)])
                if cols['externo']:
                    found = found.filtered(lambda w: not w.x_studio_ct_externo)
                out[area] = [(w.id, w.name, w.resource_calendar_id.id) for w in found]
        allowed = self._tag_wc_ids(self._param_list('mrp_oee_report.floor_tags', 'UNPlastico,Plastico'))
        for a in out:
            if allowed is not None:
                out[a] = [r for r in out[a] if r[0] in allowed]
            out[a].sort(key=lambda r: _natural_key(r[1]))
        return out

    def _calendar_info(self, calendar_ids):
        """Por calendario: minutos promedio de un turno y horas planeadas por día
        trabajado (sin franjas de descanso)."""
        info = {}
        if not calendar_ids:
            return info
        cr = self.env.cr
        where = ''
        if column_exists(cr, 'resource_calendar_attendance', 'date_to'):
            where = ' AND (a.date_to IS NULL OR a.date_to >= CURRENT_DATE)'
        cr.execute("""
            SELECT a.calendar_id, a.dayofweek, a.name, a.hour_from, a.hour_to
              FROM resource_calendar_attendance a
             WHERE a.calendar_id = ANY(%%s)
               AND COALESCE(a.day_period, '') != 'lunch'%s""" % where, (list(calendar_ids),))
        per = defaultdict(lambda: defaultdict(float))
        days = defaultdict(set)
        for cal, dow, name, hf, ht in cr.fetchall():
            m = TURN_RE.search(name or '')
            key = (dow, m.group(1) if m else name)
            per[cal][key] += max((ht or 0) - (hf or 0), 0) * 60.0
            days[cal].add(dow)
        for cal, turns in per.items():
            mins = [v for v in turns.values() if v > 0]
            if not mins:
                continue
            info[cal] = {
                'turn_min': sum(mins) / len(mins),
                'hours_day': sum(mins) / 60.0 / max(len(days[cal]), 1),
            }
        return info

    # ------------------------------------------------------------------
    # Lectura agregada de las líneas de tiempo
    # ------------------------------------------------------------------
    def _line_totals(self, wo_ids, cols):
        """{wo: {buenas, averias, last, open, run_min, shifts}}"""
        res = {}
        if not wo_ids:
            return res
        cr = self.env.cr
        qty = 'COALESCE(p.x_studio_cantidad, 0)' if cols['qty'] else '0'
        av = 'COALESCE(p.x_studio_averias, 0)' if cols['av'] else '0'
        shift = ("COUNT(DISTINCT (p.shift_date, p.shift_name)) "
                 "FILTER (WHERE p.shift_date IS NOT NULL)") if cols['shift'] else '0'
        cr.execute("""
            SELECT p.workorder_id, SUM(%s), SUM(%s),
                   MAX(COALESCE(p.date_end, p.date_start)),
                   BOOL_OR(p.date_end IS NULL),
                   SUM(p.duration) FILTER (WHERE p.loss_type IN %%s),
                   %s
              FROM mrp_workcenter_productivity p
             WHERE p.workorder_id = ANY(%%s)
             GROUP BY p.workorder_id""" % (qty, av, shift), (RUNNING_TYPES, list(wo_ids)))
        for wo, b, a, last, opn, run, shifts in cr.fetchall():
            res[wo] = {'buenas': b or 0, 'averias': a or 0, 'last': last, 'open': bool(opn),
                       'run_min': run or 0.0, 'shifts': shifts or 0}
        return res

    def _last_shifts(self, wo_ids, cols, limit=3):
        out = defaultdict(list)
        if not wo_ids or not cols['shift']:
            return out
        cr = self.env.cr
        qty = 'COALESCE(p.x_studio_cantidad, 0)' if cols['qty'] else '0'
        cr.execute("""
            SELECT * FROM (
              SELECT p.workorder_id, p.shift_date, p.shift_name, SUM(%s) AS buenas,
                     SUM(p.duration) FILTER (WHERE p.loss_type IN %%s) AS run_min,
                     ROW_NUMBER() OVER (PARTITION BY p.workorder_id
                                        ORDER BY p.shift_date DESC, p.shift_name DESC) AS rn
                FROM mrp_workcenter_productivity p
               WHERE p.workorder_id = ANY(%%s) AND p.shift_date IS NOT NULL
               GROUP BY p.workorder_id, p.shift_date, p.shift_name) s
             WHERE s.rn <= %%s""" % qty, (RUNNING_TYPES, list(wo_ids), limit))
        for wo, sdate, sname, b, run, _rn in cr.fetchall():
            m = TURN_RE.search(sname or '')
            out[wo].append({'date': sdate, 'turn': 'T%s' % m.group(1) if m else (sname or ''),
                            'buenas': b or 0, 'run_min': run or 0.0})
        return out

    def _stops(self, wo_ids, cols, limit=3):
        out = defaultdict(list)
        if not wo_ids:
            return out
        cr = self.env.cr
        lang = self.env.lang or 'en_US'
        cr.execute("""
            SELECT * FROM (
              SELECT p.workorder_id, COALESCE(l.name->>%s, l.name->>'en_US') AS motivo,
                     SUM(p.duration) AS minutos,
                     ROW_NUMBER() OVER (PARTITION BY p.workorder_id ORDER BY SUM(p.duration) DESC) AS rn
                FROM mrp_workcenter_productivity p
                JOIN mrp_workcenter_productivity_loss l ON l.id = p.loss_id
               WHERE p.workorder_id = ANY(%s) AND p.loss_type NOT IN %s
               GROUP BY p.workorder_id, motivo) s
             WHERE s.rn <= %s""", (lang, list(wo_ids), RUNNING_TYPES, limit))
        for wo, motivo, mins, _rn in cr.fetchall():
            out[wo].append({'n': motivo, 'q': '%d min' % round(mins or 0)})
        return out

    def _defects(self, pairs, limit=3):
        """Averías por causa, de mrp.averia.report (mrp_averias_execution)."""
        out = defaultdict(list)
        Rep = self.env.get('mrp.averia.report')
        if Rep is None or not pairs:
            return out
        needed = {'production_id', 'workcenter_id', 'categoria_id', 'cantidad'}
        if not needed <= set(Rep._fields):
            return out
        mo_ids = list({p[0] for p in pairs})
        try:
            rows = Rep.sudo()._read_group(
                [('production_id', 'in', mo_ids)],
                ['production_id', 'workcenter_id', 'categoria_id'], ['cantidad:sum'])
        except Exception:  # vista del reporte distinta: no se muestra
            _logger.info('Tablero de piso: no se pudo leer mrp.averia.report', exc_info=True)
            return out
        tmp = defaultdict(list)
        for mo, wc, cat, qty in rows:
            if (mo.id, wc.id) in pairs and cat and qty:
                tmp[(mo.id, wc.id)].append({'n': cat.display_name, 'q': int(qty)})
        for k, lst in tmp.items():
            lst.sort(key=lambda r: -r['q'])
            out[k] = [{'n': r['n'], 'q': '%d' % r['q']} for r in lst[:limit]]
        return out

    def _oee(self, wo_ids):
        """OEE por OT con la misma fórmula y datos del tablero (mrp.oee.line,
        que se actualiza cada 15 min)."""
        out = {}
        if not wo_ids:
            return out
        Dash = self.env['mrp.oee.dashboard']
        try:
            for key, m in Dash._agg([('workorder_id', 'in', list(wo_ids))], ['workorder_id']):
                wo = key[0]
                if wo:
                    out[wo.id] = Dash._metrics(m)
        except Exception:
            _logger.info('Tablero de piso: no se pudo calcular el OEE por OT', exc_info=True)
        return out

    def _current_stop(self, wo_ids):
        """Si la última línea cargada de la OT es una parada: motivo y desde."""
        out = {}
        if not wo_ids:
            return out
        cr = self.env.cr
        lang = self.env.lang or 'en_US'
        cr.execute("""
            SELECT DISTINCT ON (p.workorder_id) p.workorder_id, p.loss_type,
                   COALESCE(l.name->>%s, l.name->>'en_US'), p.date_start
              FROM mrp_workcenter_productivity p
              JOIN mrp_workcenter_productivity_loss l ON l.id = p.loss_id
             WHERE p.workorder_id = ANY(%s)
             ORDER BY p.workorder_id, p.date_start DESC, p.id DESC""", (lang, list(wo_ids)))
        for wo, ltype, motivo, start in cr.fetchall():
            if ltype not in RUNNING_TYPES:
                out[wo] = 'PARADA: %s desde %s' % (motivo, self._fmt_dt(start))
        return out

    def _maintenance(self, wc_ids):
        """Correctivos abiertos por CT (solo si mantenimiento lo registra)."""
        out = {}
        Req = self.env.get('maintenance.request')
        if Req is None or not wc_ids or 'workcenter_id' not in Req._fields:
            return out
        try:
            reqs = Req.sudo().search([('workcenter_id', 'in', list(wc_ids)),
                                      ('maintenance_type', '=', 'corrective'),
                                      ('stage_id.done', '=', False),
                                      ('archive', '=', False)], order='request_date desc')
        except Exception:
            _logger.info('Tablero de piso: no se pudo leer mantenimiento', exc_info=True)
            return out
        for r in reqs:
            wc = r.workcenter_id.id
            if wc not in out:
                out[wc] = 'EN MANTENIMIENTO: %s · desde %s' % (
                    r.name, r.request_date.strftime('%d/%m') if r.request_date else '?')
        return out

    def _quality_points(self):
        QP = self.env.get('quality.point')
        if QP is None or 'operation_id' not in QP._fields:
            return None
        return QP.sudo()

    def _instr_flags(self, wos):
        """{wo: True} si la operación tiene descripción o pasos de instrucciones."""
        flags = {}
        ops = wos.mapped('operation_id')
        if not ops:
            return flags
        with_note = {op.id for op in ops if op.note and op.note not in ('<p><br></p>', '<p></p>')}
        steps = set()
        QP = self._quality_points()
        if QP is not None:
            for op, _c in QP._read_group([('operation_id', 'in', ops.ids)], ['operation_id'], ['__count']):
                steps.add(op.id)
        for wo in wos:
            if wo.operation_id.id in with_note or wo.operation_id.id in steps:
                flags[wo.id] = True
        return flags

    @api.model
    def get_instructions(self, workorder_id):
        """Descripción e instrucciones (pasos) de la operación. Solo lectura."""
        wo = self.env['mrp.workorder'].browse(int(workorder_id)).exists()
        if not wo or not wo.operation_id:
            return {}
        op = wo.operation_id
        steps = []
        QP = self._quality_points()
        if QP is not None:
            for qp in QP.search([('operation_id', '=', op.id)], order='sequence, id'):
                steps.append({'t': qp.title or qp.name or '',
                              'note': (qp.note or '') if 'note' in qp._fields else ''})
        slide = ''
        if 'worksheet_google_slide' in op._fields and op.worksheet_type == 'google_slide':
            slide = op.worksheet_google_slide or ''
        return {'op': wo.production_id.name.replace('WH/MO/', ''), 'oper': wo.name,
                'note': op.note or '', 'steps': steps, 'slide': slide}

    # ------------------------------------------------------------------
    # OP padre / hijas y parciales
    # ------------------------------------------------------------------
    def _family_done(self, production, operation_id, cols):
        """(total pedido de la OP con todos sus parciales, buenas registradas en
        esta operación en los OTROS parciales, número de parciales)."""
        base = _base(production.name)
        fam = self.env['mrp.production'].search([
            '|', ('name', '=', base), ('name', '=like', base + '-___'),
            ('state', '!=', 'cancel')])
        total = sum(fam.mapped('product_qty'))
        others = fam - production
        done_others = 0.0
        if others and operation_id:
            wos = self.env['mrp.workorder'].search([
                ('production_id', 'in', others.ids), ('operation_id', '=', operation_id)])
            tots = self._line_totals(wos.ids, cols)
            done_others = sum(t['buenas'] for t in tots.values())
        return total, done_others, len(fam)

    def _last_ops(self, production):
        """OT de la OP que no bloquean a ninguna otra (la última operación)."""
        wos = production.workorder_ids.filtered(lambda w: w.state != 'cancel')
        return wos.filtered(lambda w: not (w.needed_by_workorder_ids & wos))

    def _children_status(self, parent, cols):
        """Por producto hijo: necesita (para toda la OP con parciales) y físico
        (buenas registradas en la última operación de todas sus OP hijas)."""
        kids = parent._get_children().filtered(lambda p: p.state != 'cancel')
        if not kids:
            return [], kids
        base = _base(parent.name)
        fam = self.env['mrp.production'].search([
            '|', ('name', '=', base), ('name', '=like', base + '-___'),
            ('state', '!=', 'cancel')])
        fam_qty = sum(fam.mapped('product_qty')) or parent.product_qty or 1.0
        need = defaultdict(float)
        for mv in fam.move_raw_ids.filtered(lambda m: m.state != 'cancel'):
            need[mv.product_id.id] += mv.product_uom_qty
        last_wos = self.env['mrp.workorder']
        for kid in kids:
            last_wos |= self._last_ops(kid)
        tots = self._line_totals(last_wos.ids, cols)
        phys = defaultdict(float)
        mos = defaultdict(list)
        for wo in last_wos:
            phys[wo.production_id.product_id.id] += tots.get(wo.id, {}).get('buenas', 0)
        for kid in kids:
            mos[kid.product_id.id].append(kid)
        rows = []
        for pid, kid_list in mos.items():
            product = kid_list[0].product_id
            n = need.get(pid) or fam_qty
            rows.append({
                'product_id': pid,
                'name': product.name,
                'mos': sorted({_base(k.name) for k in kid_list}),
                'parciales': len(kid_list),
                'need': n, 'phys': phys.get(pid, 0.0),
                'per_unit': n / fam_qty,
                'state': 'ok' if phys.get(pid, 0.0) >= n else ('part' if phys.get(pid, 0.0) > 0 else 'no'),
            })
        rows.sort(key=lambda r: r['name'] or '')
        return rows, kids

    # ------------------------------------------------------------------
    # API del cliente
    # ------------------------------------------------------------------
    @api.model
    def get_floor_data(self, params=None):
        params = params or {}
        cols = self._cols()
        areas = self._area_workcenters(cols)
        area = params.get('area') or 'inyectoras'
        if area not in areas:
            area = 'inyectoras'
        wcs = areas[area]
        wc_ids = [w[0] for w in wcs]
        cal_info = self._calendar_info({w[2] for w in wcs if w[2]})
        now = fields.Datetime.now()
        cr = self.env.cr

        ciclo = 'wo.ciclo_meta' if cols['ciclo'] else 'NULL'
        cr.execute("""
            SELECT wo.id, wo.workcenter_id, wo.production_id, wo.date_start
              FROM mrp_workorder wo
             WHERE wo.state = 'progress' AND wo.workcenter_id = ANY(%s)""", (wc_ids or [0],))
        rows = cr.fetchall()
        tots = self._line_totals([r[0] for r in rows], cols)
        dormant_days = int(self.env['ir.config_parameter'].sudo().get_param(
            'mrp_oee_report.floor_dormant_days', 10) or 10)
        limit = now - timedelta(days=dormant_days)
        parallel = self._tag_wc_ids(self._param_list('mrp_oee_report.parallel_tags', '')) or set()
        wc_names = {w[0]: w[1] for w in wcs}
        # 1.5.0: "Ver todas" (por defecto) = una tarjeta por cada OT en proceso,
        # dormidas incluidas (atenuadas). "Solo activas" = regla de la 1.4.1.
        show_all = params.get('show_all', True)
        by_wc = defaultdict(list)
        dormant = []
        dorm_age = {}
        for wo_id, wc_id, mo_id, dstart in rows:
            last = tots.get(wo_id, {}).get('last')
            act = max([d for d in (last, dstart) if d], default=None)
            if not act or act < limit:
                dormant.append((wo_id, wc_id, last, act))
                dorm_age[wo_id] = int((now - act).total_seconds() // 86400) if act else None
                if show_all:
                    by_wc[wc_id].append((act or datetime.min, wo_id, mo_id))
            else:
                by_wc[wc_id].append((act, wo_id, mo_id))
        # OT activa = la del registro más reciente; las demás, "también abiertas".
        also = {}
        for wc_id in list(by_wc):
            lst = sorted(by_wc[wc_id], reverse=True)
            if wc_id in parallel or show_all:
                by_wc[wc_id] = [x[1] for x in lst]
                continue
            main = lst[0]
            by_wc[wc_id] = [main[1]]
            others = []
            for _a, _w, mo in lst[1:]:
                if mo != main[2] and mo not in others:
                    others.append(mo)
            also[main[1]] = others
        wo_ids = [w for lst in by_wc.values() for w in lst]
        Wo = self.env['mrp.workorder'].browse(wo_ids)
        mo_names = {}
        mo_all = {m for lst in also.values() for m in lst}
        if mo_all:
            cr.execute('SELECT id, name FROM mrp_production WHERE id = ANY(%s)', (list(mo_all),))
            mo_names = dict(cr.fetchall())
        oee = self._oee(wo_ids)
        cur_stop = self._current_stop(wo_ids)
        maint = self._maintenance(wc_ids)
        instr = self._instr_flags(Wo)
        shifts = self._last_shifts(wo_ids, cols)
        stops = self._stops(wo_ids, cols)
        pairs = {(wo.production_id.id, wo.workcenter_id.id) for wo in Wo}
        defects = self._defects(pairs)

        # Ciclo meta por OT (s/pieza): el congelado de mrp_averias_execution o
        # el de la operación de la LdM (time_cycle_manual = min/unidad).
        ciclos = {}
        if wo_ids:
            cr.execute("""
                SELECT wo.id, %s, rw.time_cycle_manual
                  FROM mrp_workorder wo
                  LEFT JOIN mrp_routing_workcenter rw ON rw.id = wo.operation_id
                 WHERE wo.id = ANY(%%s)""" % ciclo, (wo_ids,))
            for wid, cm, tcm in cr.fetchall():
                ciclos[wid] = cm or ((tcm or 0) * 60.0)

        # Datos extra de la OP (Studio)
        extra = {}
        mo_ids = list({wo.production_id.id for wo in Wo})
        dues = self._due_dates(mo_ids, cols)
        if mo_ids:
            sel = ['mp.id', 'mp.date_deadline', 'mp.origin']
            sel.append('mp.x_studio_fecha_entrega' if cols['entrega'] else 'NULL')
            sel.append('mp.x_studio_fda_link' if cols['fda'] else 'NULL')
            sel.append('mp.x_studio_orden_venta' if cols['ov'] else 'NULL')
            sel.append('mp.x_studio_cliente' if cols['cliente'] else 'NULL')
            cr.execute('SELECT %s FROM mrp_production mp WHERE mp.id = ANY(%%s)' % ', '.join(sel), (mo_ids,))
            fetched = cr.fetchall()
            pids = list({r[6] for r in fetched if r[6]})
            partners = {}
            if pids:
                partners = {p.id: p.name for p in self.env['res.partner'].sudo().browse(pids)}
            for mid, deadline, origin, entrega, fda, ov, cli in fetched:
                extra[mid] = {'due': dues.get(mid), 'fda': fda or '', 'ov': ov or origin or '',
                              'origin': origin or '', 'cliente': partners.get(cli, '')}

        # Último trabajo de las máquinas sin OT en proceso
        idle_wcs = [w for w in wc_ids if w not in by_wc]
        last_done = {}
        if idle_wcs:
            cr.execute("""
                SELECT DISTINCT ON (wo.workcenter_id) wo.workcenter_id, mp.name, wo.date_finished
                  FROM mrp_workorder wo JOIN mrp_production mp ON mp.id = wo.production_id
                 WHERE wo.workcenter_id = ANY(%s) AND wo.state = 'done'
                 ORDER BY wo.workcenter_id, wo.date_finished DESC NULLS LAST""", (idle_wcs,))
            for wcid, moname, fin in cr.fetchall():
                last_done[wcid] = 'Última: OP %s · terminó %s' % (moname.replace('WH/MO/', ''), self._fmt_dt(fin))

        parent_cache, source_cache = {}, {}
        dorm_by_wc = defaultdict(int)
        for _w, wc_id, _l, _a in dormant:
            dorm_by_wc[wc_id] += 1
        cards = []
        for wc_id, wc_name, cal in wcs:
            info = cal_info.get(cal) or {'turn_min': 480.0, 'hours_day': 24.0}
            if wc_id not in by_wc:
                txt = last_done.get(wc_id, 'Sin órdenes terminadas')
                n = dorm_by_wc.get(wc_id) if not show_all else 0
                if n:
                    txt += ' · %d OT dormida%s' % (n, 's' if n > 1 else '')
                cards.append({'key': 'wc%d' % wc_id, 'wc_id': wc_id, 'm': wc_name, 'idle': True,
                              'idle_txt': txt, 'mant': maint.get(wc_id, '')})
                continue
            for wo in self.env['mrp.workorder'].browse(by_wc[wc_id]):
                card = self._card(wo, wc_name, info, tots, shifts, stops, defects,
                                  ciclos, extra, cols, now, parent_cache, source_cache)
                card['also'] = ', '.join(mo_names.get(m, '').replace('WH/MO/', '')
                                         for m in also.get(wo.id, []))
                card['oee'] = (oee.get(wo.id) or {}).get('oee')
                card['parada'] = cur_stop.get(wo.id, '')
                card['mant'] = maint.get(wc_id, '')
                card['instr'] = bool(instr.get(wo.id))
                if wo.id in dorm_age:
                    d = dorm_age[wo.id]
                    card['dorm'] = 'DORMIDA · %s' % ('sin registro' if d is None else '%d días' % d)
                cards.append(card)
        dorm_rows = []
        if dormant:
            dW = {w.id: w for w in self.env['mrp.workorder'].browse([d[0] for d in dormant])}
            for wo_id, wc_id, last, act in dormant:
                w = dW[wo_id]
                dorm_rows.append({
                    'key': wo_id,
                    'op': w.production_id.name.replace('WH/MO/', ''), 'oper': w.name,
                    'm': wc_names.get(wc_id, ''),
                    'last': self._fmt_dt(last, with_time=False) if last else 'sin registro',
                    'dias': int((now - act).total_seconds() // 86400) if act else None,
                    'buenas': tots.get(wo_id, {}).get('buenas', 0),
                    'qty': w.qty_production,
                })
            dorm_rows.sort(key=lambda r: -(r['dias'] if r['dias'] is not None else 99999))
        tabs = [{'key': a, 'label': lbl, 'count': len(areas[a])} for a, lbl in AREAS if areas[a]]
        sums = defaultdict(int)
        for c in cards:
            st = 'idle' if c.get('idle') else c['status']
            sums[st] += 1
            if st not in ('idle', 'close', 'wait'):
                sums['run'] += 1
        return {
            'show_all': show_all,
            'area': area, 'tabs': tabs, 'dormant': dorm_rows, 'dormant_days': dormant_days,
            'rotate_s': int(self.env['ir.config_parameter'].sudo().get_param(
                'mrp_oee_report.floor_rotate_s', 60) or 60),
            'machines': [{'id': w[0], 'name': w[1]} for w in wcs],
            'cards': cards,
            'sums': dict(sums),
            'updated': self._fmt_dt(now),
            'refresh_s': int(self.env['ir.config_parameter'].sudo().get_param(
                'mrp_oee_report.floor_refresh_s', 300) or 300),
        }

    def _card(self, wo, wc_name, info, tots, shifts, stops, defects, ciclos, extra, cols,
              now, parent_cache, source_cache):
        mo = wo.production_id
        t = tots.get(wo.id, {'buenas': 0, 'averias': 0, 'last': None, 'open': False,
                             'run_min': 0.0, 'shifts': 0})
        qty = wo.qty_production or mo.product_qty or 0.0
        buenas, averias = t['buenas'], t['averias']
        pend = max(qty - buenas, 0.0)
        ciclo = ciclos.get(wo.id) or 0.0
        ex = extra.get(mo.id, {})
        turn_min = info['turn_min']
        exp = int(math.ceil(qty * ciclo / 60.0 / turn_min)) if ciclo and turn_min else 0

        # Ritmo real (piezas por minuto en marcha) para proyectar.
        rate = (buenas + averias) / t['run_min'] if t['run_min'] else (60.0 / ciclo if ciclo else 0)
        due = ex.get('due') or {}
        # Una hija se despacha con su padre: toma las fechas de la OP padre.
        if mo.id not in source_cache:
            source_cache[mo.id] = mo._get_sources().filtered(lambda p: p.state != 'cancel')[:1]
        src_mo = source_cache[mo.id]
        if src_mo:
            due = self._due_dates([src_mo.id], cols).get(src_mo.id, due)
        dinfo = self._due_info(due, now)
        deadline = dinfo['date']
        status = 'ok'
        end_txt = ''
        if pend <= 0:
            status = 'close'
        elif buenas <= 0 and not t['run_min']:
            status = 'setup'
        if status == 'ok' and dinfo['late']:
            status = 'late'
        elif status == 'ok' and dinfo['risk']:
            status = 'risk'
            end_txt = 'despacho previsto %s' % dinfo['desp_txt']
        elif status == 'ok' and deadline and rate:
            run_hours = pend / rate / 60.0
            days = run_hours / max(info['hours_day'], 1.0)
            proj = now + timedelta(days=days)
            end_txt = 'fin estimado %s' % self._fmt_dt(proj, with_time=False)
            if proj > deadline:
                status = 'risk'

        # Parciales
        total, done_others, n_fam = self._family_done(mo, wo.operation_id.id, cols)
        parc = ''
        if n_fam > 1:
            parc = 'Parcial %d · OP total %s de %s' % (
                int(mo.name.rsplit('-', 1)[-1]) if PARTIAL_RE.search(mo.name) else 1,
                '{:,.0f}'.format(done_others + buenas).replace(',', '.'),
                '{:,.0f}'.format(total).replace(',', '.'))

        # Proceso anterior (OT de la que depende dentro de la misma OP)
        prev = ''
        prevs = wo.blocked_by_workorder_ids.filtered(lambda w: w.state != 'cancel')
        if prevs:
            ptots = self._line_totals(prevs.ids, cols)
            p = prevs[0]
            done = ptots.get(p.id, {}).get('buenas', 0)
            prev = 'Antes: %s · %s hechas%s' % (
                p.name, '{:,.0f}'.format(done).replace(',', '.'),
                ' (terminada)' if p.state == 'done' else '')

        # OP padre / hija (regla: hijas solo para la última operación)
        kind, rel, needs, can_txt = '', '', [], ''
        if mo.id not in parent_cache:
            parent_cache[mo.id] = self._children_status(mo, cols)
        kid_rows, _kids = parent_cache[mo.id]
        is_last = wo in self._last_ops(mo)
        if kid_rows:
            kind = 'PADRE'
            if is_last:
                can = min((r['phys'] / r['per_unit']) if r['per_unit'] else 0 for r in kid_rows)
                can_units = max(can - done_others - buenas, 0.0)
                for r in kid_rows:
                    needs.append({
                        'label': '%s %s' % (r['name'], '✓' if r['state'] == 'ok' else
                                            '{:,.0f}'.format(r['phys']).replace(',', '.')),
                        'name': r['name'], 'state': r['state'],
                        'q': '%s / %s' % ('{:,.0f}'.format(r['phys']).replace(',', '.'),
                                          '{:,.0f}'.format(r['need']).replace(',', '.')),
                    })
                if can_units < pend:
                    can_txt = 'Puede avanzar: %s más' % '{:,.0f}'.format(can_units).replace(',', '.')
                    if can_units <= 0 and status not in ('close',):
                        status = 'wait'
        if not kind and src_mo:
            kind = 'HIJA'
            rel = 'Para OP padre %s · %s' % (_base(src_mo.name).replace('WH/MO/', ''), src_mo.product_id.name)
        rel = can_txt or parc or rel or prev

        stale = bool(t['last']) and (now - t['last']).total_seconds() > STALE_HOURS * 3600
        sh = []
        for s in shifts.get(wo.id, []):
            perf = None
            if s['run_min'] and ciclo and s['buenas']:
                perf = round(100.0 * s['buenas'] * ciclo / 60.0 / s['run_min'])
            sh.append({'t': '%s %s' % (s['date'].strftime('%d/%m'), s['turn']),
                       'q': '{:,.0f}'.format(s['buenas']).replace(',', '.'),
                       'p': '%d %%' % perf if perf is not None else '—',
                       'lvl': 'good' if perf and perf >= 90 else ('warn' if perf and perf >= 75 else 'bad' if perf else 'none')})
        ent = dinfo['txt']
        meta_h = round(3600.0 / ciclo) if ciclo else 0
        meta_t = round(turn_min * 60.0 / ciclo) if ciclo else 0
        if status == 'close':
            ent = 'Lista: terminar la operación'
        return {
            'key': 'wo%d' % wo.id, 'wo_id': wo.id, 'mo_id': mo.id, 'wc_id': wo.workcenter_id.id,
            'm': wc_name, 'idle': False, 'status': status,
            'mo_state': MO_STATE.get(mo.state, mo.state or ''),
            # El origen de una hija es su OP padre (ya está en "Para OP padre").
            'origin': '' if (ex.get('origin') or '').startswith('WH/') else (ex.get('origin') or ''),
            'cliente': ex.get('cliente', ''),
            'meta_h': meta_h, 'meta_t': meta_t,
            'op': mo.name.replace('WH/MO/', ''), 'oper': wo.name,
            'prod': self._product_name(mo.product_id),
            'qty': qty, 'buenas': buenas, 'averias': averias, 'pend': pend,
            'over': max(buenas - qty, 0.0),
            'pct': min(100, round(100.0 * buenas / qty)) if qty else 0,
            'av_pct': round(100.0 * averias / (buenas + averias), 1) if (buenas + averias) else 0.0,
            'done': t['shifts'], 'exp': exp, 'ciclo': round(ciclo, 2),
            'last': self._ago(t['last']) or 'sin registro', 'stale': stale or not t['last'],
            'open': t['open'], 'kind': kind, 'rel': rel, 'needs': needs,
            'ent': ent, 'ent_kind': dinfo['kind'], 'end_txt': end_txt, 'fda': ex.get('fda', ''),
            'av3': defects.get((mo.id, wo.workcenter_id.id), []),
            'par3': stops.get(wo.id, []), 'sh': sh,
        }

    @api.model
    def get_project(self, production_id):
        """Proyecto de una OP: su padre (o ella misma si tiene hijas), las hijas
        con lo físico frente a lo que se necesita, y las operaciones en orden."""
        cols = self._cols()
        mo = self.env['mrp.production'].browse(int(production_id)).exists()
        if not mo:
            return {}
        rows, kids = self._children_status(mo, cols)
        root = mo
        if not kids:
            src = mo._get_sources().filtered(lambda p: p.state != 'cancel')[:1]
            if src:
                root = src
                rows, kids = self._children_status(root, cols)
        wos = root.workorder_ids.filtered(lambda w: w.state != 'cancel').sorted(
            lambda w: (w.operation_id.sequence if w.operation_id else 0, w.id))
        tots = self._line_totals(wos.ids, cols)
        state_lbl = {'done': 'Hecha', 'progress': 'En proceso', 'ready': 'Lista',
                     'waiting': 'Esperando', 'pending': 'Esperando otra OT'}
        last = self._last_ops(root)
        ops = []
        for i, w in enumerate(wos, 1):
            ops.append({
                'i': i, 'n': w.name, 'ct': w.workcenter_id.name,
                'st': state_lbl.get(w.state, w.state), 'state': w.state,
                'done': '{:,.0f}'.format(tots.get(w.id, {}).get('buenas', 0)).replace(',', '.'),
                'need': 'todas las hijas' if (w in last and rows) else '—',
            })
        dinfo = self._due_info(self._due_dates([root.id], cols).get(root.id), fields.Datetime.now())
        return {
            'mo': root.name, 'prod': self._product_name(root.product_id),
            'qty': '{:,.0f}'.format(root.product_qty).replace(',', '.'),
            'ent': dinfo['txt'],
            'kids': [{'mo': ', '.join(r['mos']).replace('WH/MO/', ''),
                      'n': r['name'] + (' (%d parciales)' % r['parciales'] if r['parciales'] > 1 else ''),
                      'q': '%s / %s' % ('{:,.0f}'.format(r['phys']).replace(',', '.'),
                                        '{:,.0f}'.format(r['need']).replace(',', '.')),
                      'state': r['state']} for r in rows],
            'ops': ops,
        }
