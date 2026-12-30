# -*- coding: utf-8 -*-
"""Pantallas de la 1.5.0: Ejecución, Proyectos y Huecos de registro.

Todas son de solo consulta y leen en vivo:
* Ejecución (mrp.oee.exec): la operación siguiente de cada OP abierta, qué
  tiene disponible (físico) y la decisión: arrancar, arranca corto o no puede.
* Proyectos (mrp.oee.projects): OP padre con sus hijas, agrupadas por OV y
  cliente, ordenadas por "despachar a más tardar". Se descarga en Excel.
* Huecos (mrp.oee.gaps): por máquina y turno, el tiempo del calendario que no
  tiene ninguna línea en el Seguimiento de tiempo.

Fechas (decisión 29-12): "despachar a más tardar" = Fecha Entrega de la OP
(la de la OV, que la UN pone ya restando los días de envío). Sin ella, la
fecha límite de la OP como "Prevista". Una hija usa las de su OP padre.
Prioridad: 1 vencido, 2 en riesgo (despacho previsto después del máximo),
3 a 7 días o menos, 4 resto; desempata la estrella de prioridad de la OP.
"""
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models

from .mrp_oee_floor import AREAS
from .oee_sql import column_exists

_logger = logging.getLogger(__name__)

OPEN_MO = ('confirmed', 'progress', 'to_close')
DIAS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']
WO_STATE = {'done': 'Hecha', 'progress': 'En proceso', 'ready': 'Lista',
            'waiting': 'Esperando material', 'pending': 'Esperando otra OT', 'cancel': 'Cancelada'}
HORIZONS = {'late': (None, -1), 'week': (None, 7), 'two': (None, 14), 'month': (None, 30)}


def _n(v):
    return '{:,.0f}'.format(v or 0).replace(',', '.')


class MrpOeePlanBase(models.AbstractModel):
    """Lectura común: OP abiertas, sus operaciones en orden, buenas y fechas."""
    _name = 'mrp.oee.plan.base'
    _description = 'Pantallas de planta: datos comunes'

    @property
    def _floor(self):
        return self.env['mrp.oee.floor']

    def _open_mos(self, cols):
        """OP abiertas con su OV y cliente (si hay ventas instalado)."""
        cr = self.env.cr
        has_so = column_exists(cr, 'procurement_group', 'sale_id')
        sel = ['mp.id', 'mp.name', 'mp.product_id', 'mp.product_qty', 'mp.state', 'mp.origin',
               'mp.priority', 'mp.reservation_state',
               'mp.x_studio_orden_venta' if cols['ov'] else 'NULL',
               'mp.x_studio_cliente' if cols['cliente'] else 'NULL',
               'so.name' if has_so else 'NULL', 'so.partner_id' if has_so else 'NULL']
        join = ('LEFT JOIN procurement_group pg ON pg.id = mp.procurement_group_id '
                'LEFT JOIN sale_order so ON so.id = pg.sale_id') if has_so else ''
        cr.execute('SELECT %s FROM mrp_production mp %s WHERE mp.state IN %%s'
                   % (', '.join(sel), join), (OPEN_MO,))
        keys = ['id', 'name', 'product_id', 'qty', 'state', 'origin', 'priority', 'reserv',
                'ov', 'cli', 'so', 'so_partner']
        return {r[0]: dict(zip(keys, r)) for r in cr.fetchall()}

    def _ops(self, mo_ids):
        """{mo: [op dict en orden]} con buenas y averías de cada operación."""
        if not mo_ids:
            return {}
        cr = self.env.cr
        # Cantidad de la operación = la de la OP menos la "Cantidad llevada"
        # (qty_reported_from_previous_wo: Odoo la llena en backorders y en la
        # continuación de un cambio de máquina, caso C1 del hora a hora).
        carried = ('COALESCE(wo.qty_reported_from_previous_wo, 0)'
                   if column_exists(cr, 'mrp_workorder', 'qty_reported_from_previous_wo') else '0')
        cr.execute("""
            SELECT wo.id, wo.production_id, wo.name, wo.state, wo.workcenter_id, wc.name,
                   mp.product_qty - %s, COALESCE(rw.sequence, 0), wo.date_finished
              FROM mrp_workorder wo
              JOIN mrp_production mp ON mp.id = wo.production_id
              JOIN mrp_workcenter wc ON wc.id = wo.workcenter_id
              LEFT JOIN mrp_routing_workcenter rw ON rw.id = wo.operation_id
             WHERE wo.production_id = ANY(%%s) AND wo.state != 'cancel'
             ORDER BY wo.production_id, COALESCE(rw.sequence, 0), wo.id""" % carried, (list(mo_ids),))
        rows = cr.fetchall()
        tots = self._floor._line_totals([r[0] for r in rows], self._floor._cols())
        out = defaultdict(list)
        for wid, mo, name, st, wc, wcn, qty, _seq, fin in rows:
            t = tots.get(wid, {})
            out[mo].append({'id': wid, 'name': name, 'state': st, 'wc': wc, 'wcn': wcn,
                            'qty': qty or 0.0, 'buenas': t.get('buenas', 0.0),
                            'averias': t.get('averias', 0.0), 'last': t.get('last'),
                            'fin': fin})
        return out

    def _parents(self, mos):
        """{hija: padre} por el origen (la hija nace con origen = nombre de la padre)."""
        names = {m['name']: mid for mid, m in mos.items()}
        out = {}
        missing = {m['origin'] for m in mos.values()
                   if m['origin'] and m['origin'].startswith('WH/') and m['origin'] not in names}
        extra = {}
        if missing:
            self.env.cr.execute('SELECT name, id FROM mrp_production WHERE name = ANY(%s)', (list(missing),))
            extra = dict(self.env.cr.fetchall())
        for mid, m in mos.items():
            o = m['origin'] or ''
            pid = names.get(o) or extra.get(o)
            if pid and pid != mid:
                out[mid] = pid
        return out

    def _priority(self, dinfo, star):
        if dinfo['kind'] == 'none':
            return 5
        if dinfo['late']:
            return 1
        if dinfo['risk']:
            return 2
        if dinfo['days'] is not None and dinfo['days'] <= 7:
            return 3
        return 4

    def _in_horizon(self, dinfo, horizon):
        if horizon in (None, '', 'all'):
            return True
        if horizon == 'nodate':
            return dinfo['kind'] == 'none'
        if dinfo['kind'] == 'none':
            return False
        if horizon == 'late':
            return dinfo['late']
        lim = HORIZONS.get(horizon, (None, 9999))[1]
        return dinfo['days'] <= lim

    def _partners(self, ids):
        ids = [i for i in set(ids) if i]
        if not ids:
            return {}
        return {p.id: p.name for p in self.env['res.partner'].sudo().browse(ids)}

    def _area_wc(self, area):
        if not area or area == 'all':
            return None
        areas = self._floor._area_workcenters(self._floor._cols())
        return {w[0] for w in areas.get(area, [])}


    def _kid_rows_batch(self, parent_ids, mos, ops, kids_of):
        """Hijas de varias OP padre en lote (misma regla que la Horizontal):
        necesita = lo que piden los componentes de la padre y sus parciales
        abiertos; físico = buenas de la última operación de cada hija."""
        out = {}
        if not parent_ids:
            return out
        base = lambda n: n.rsplit('-', 1)[0] if len(n.rsplit('-', 1)) == 2 and n.rsplit('-', 1)[1].isdigit() and len(n.rsplit('-', 1)[1]) == 3 else n
        fam = defaultdict(list)
        for mid, m in mos.items():
            fam[base(m['name'])].append(mid)
        all_fam = {f for pid in parent_ids for f in fam[base(mos[pid]['name'])]}
        self.env.cr.execute("""
            SELECT raw_material_production_id, product_id, SUM(product_uom_qty)
              FROM stock_move WHERE raw_material_production_id = ANY(%s) AND state != 'cancel'
             GROUP BY raw_material_production_id, product_id""", (list(all_fam),))
        raw = defaultdict(lambda: defaultdict(float))
        for mo, prod, q in self.env.cr.fetchall():
            raw[mo][prod] += q or 0.0
        names = {}
        kid_prods = {mos[k]['product_id'] for pid in parent_ids for k in kids_of.get(pid, [])}
        for p in self.env['product.product'].browse(list(kid_prods)):
            names[p.id] = p.name
        for pid in parent_ids:
            fids = fam[base(mos[pid]['name'])]
            fam_qty = sum(mos[f]['qty'] for f in fids) or mos[pid]['qty'] or 1.0
            need = defaultdict(float)
            for f in fids:
                for prod, q in raw[f].items():
                    need[prod] += q
            phys = defaultdict(float)
            prods = []
            for k in kids_of.get(pid, []):
                kl = ops.get(k) or []
                prod = mos[k]['product_id']
                if prod not in prods:
                    prods.append(prod)
                phys[prod] += kl[-1]['buenas'] if kl else 0.0
            rows = []
            for prod in prods:
                n = need.get(prod) or fam_qty
                ph = phys[prod]
                rows.append({'name': names.get(prod, ''), 'need': n, 'phys': ph, 'per_unit': n / fam_qty,
                             'state': 'ok' if ph >= n else ('part' if ph > 0 else 'no')})
            out[pid] = sorted(rows, key=lambda r: r['name'])
        return out


class MrpOeeExec(models.AbstractModel):
    _name = 'mrp.oee.exec'
    _inherit = 'mrp.oee.plan.base'
    _description = 'Pantalla Ejecución: qué puede arrancar'

    @api.model
    def get_exec_data(self, params=None):
        params = params or {}
        F = self._floor
        cols = F._cols()
        now = fields.Datetime.now()
        mos = self._open_mos(cols)
        ops = self._ops(list(mos))
        parents = self._parents(mos)
        dues = F._due_dates(list(set(mos) | set(parents.values())), cols)
        area_wcs = self._area_wc(params.get('area'))
        horizon = params.get('horizon') or 'two'
        text = (params.get('search') or '').strip().upper()
        av_lim = float(self.env['ir.config_parameter'].sudo().get_param(
            'mrp_oee_report.exec_av_pct', 5) or 5)
        partners = self._partners([m['cli'] or m['so_partner'] for m in mos.values()])
        self.env['product.product'].browse({m['product_id'] for m in mos.values()}).mapped('name')  # precarga
        kids_of = defaultdict(list)
        for kid, par in parents.items():
            kids_of[par].append(kid)

        # Padres cuya operación siguiente es la última: sus hijas, en lote.
        last_parents = []
        for mid in kids_of:
            lst = ops.get(mid) or []
            nxt = next((i for i, o in enumerate(lst) if o['state'] != 'done'), None)
            if mid in mos and nxt is not None and nxt == len(lst) - 1:
                last_parents.append(mid)
        kid_rows = self._kid_rows_batch(last_parents, mos, ops, kids_of)
        rows, alerts = [], []
        counts = {'go': 0, 'short': 0, 'no': 0, 'run': 0, 'close': 0}
        for mid, m in mos.items():
            lst = ops.get(mid) or []
            if not lst:
                continue
            nxt_i = next((i for i, o in enumerate(lst) if o['state'] != 'done'), None)
            due = dues.get(parents.get(mid), {}) if parents.get(mid) else dues.get(mid, {})
            if parents.get(mid) and not (due.get('max') or due.get('prev')):
                due = dues.get(mid, {})
            dinfo = F._due_info(due, now)
            # Alertas de averías aguas arriba (operaciones con piezas, por encima del umbral)
            for o in lst:
                tot = o['buenas'] + o['averias']
                if tot >= 50 and o['averias'] / tot * 100 > av_lim:
                    # 1.5.1: a producir frente a buenas, para saber si las averías dejan faltante.
                    falta = max(o['qty'] - o['buenas'], 0.0)
                    pct = o['averias'] / tot * 100
                    head = 'A producir %s · buenas %s · averías %s (%.1f %%) en %s.' % (
                        _n(o['qty']), _n(o['buenas']), _n(o['averias']), pct, o['wcn'])
                    if o['state'] == 'done' and falta > 0:
                        tag, sev = 'FALTANTE POR AVERÍAS', -2
                        txt = head + ' Terminó con %s menos: la operación siguiente arranca corta o hay que reponer.' % _n(falta)
                    elif falta > 0:
                        brutas = falta / (1 - pct / 100.0) if pct < 100 else falta
                        tag, sev = 'AVERÍAS · FALTAN %s' % _n(falta), -1
                        txt = head + ' Faltan %s buenas; con este %% de averías hay que fabricar unas %s más.' % (_n(falta), _n(brutas))
                    else:
                        tag, sev = 'AVERÍAS · CUMPLIÓ', 600
                        txt = head + ' Cumplió la cantidad, pero el % de averías es alto: revisar la causa.'
                    alerts.append({'k': 'av', 'tag': tag, 'o': sev * 1000 + (dinfo['days'] if dinfo['days'] is not None else 999),
                                   'title': 'OP %s · %s' % (m['name'].replace('WH/MO/', ''), o['name']), 'txt': txt})
                if o['state'] != 'done' and o['qty'] and o['buenas'] > o['qty'] * 1.1:
                    alerts.append({'k': 'over', 'tag': 'SOBRE LO PEDIDO', 'o': 500,
                                   'title': 'OP %s · %s' % (m['name'].replace('WH/MO/', ''), o['name']),
                                   'txt': '%s de %s (%d %%). Revisar si se cierra.'
                                          % (_n(o['buenas']), _n(o['qty']), round(o['buenas'] / o['qty'] * 100))})
            if nxt_i is None:
                op = lst[-1]
                decision, dkind = 'Cerrar la OP: todas las operaciones están hechas', 'close'
                comp, need, phys, falta = '—', '', '', ''
            else:
                op = lst[nxt_i]
                pend = max(op['qty'] - op['buenas'], 0.0)
                is_last = nxt_i == len(lst) - 1
                comp, need, phys, falta = '', op['qty'], 0.0, 0.0
                can = None
                if is_last and kids_of.get(mid):
                    # Padre: todas las hijas se exigen para la última operación (regla b).
                    krows = kid_rows.get(mid) or []
                    if krows:
                        can = min((r['phys'] / r['per_unit']) if r['per_unit'] else 0 for r in krows)
                        can = max(can - op['buenas'], 0.0)
                        worst = sorted(krows, key=lambda r: (r['phys'] / r['need']) if r['need'] else 1)[0]
                        comp = 'Hijas: ' + ', '.join('%s %s' % (r['name'], '✓' if r['state'] == 'ok' else
                                                                _n(r['phys']) + '/' + _n(r['need']))
                                                     for r in krows)
                        need, phys = worst['need'], worst['phys']
                        falta = max(worst['need'] - worst['phys'], 0.0)
                        missing = [r['name'] for r in krows if r['state'] != 'ok']
                if can is None and nxt_i > 0:
                    prev = lst[nxt_i - 1]
                    comp = 'Antes: %s (%s)' % (prev['name'], WO_STATE.get(prev['state'], prev['state']))
                    phys = prev['buenas']
                    falta = max(op['qty'] - prev['buenas'], 0.0)
                    can = max(prev['buenas'] - op['buenas'], 0.0)
                    missing = [prev['name']]
                if can is None:
                    comp = 'Materia prima: %s' % ('reservada' if m['reserv'] == 'assigned' else 'sin reservar en Odoo')
                    phys, falta = '', ''
                    can = pend
                    missing = []
                if op['state'] == 'progress':
                    decision, dkind = 'En curso en %s' % op['wcn'], 'run'
                    if can < pend:
                        decision += ' · alcanza para %s más' % _n(can)
                elif can >= pend and pend > 0:
                    decision, dkind = 'Arrancar', 'go'
                    if comp.startswith('Materia prima') and m['reserv'] != 'assigned':
                        decision = 'Arrancar · verificar materia prima'
                elif can > 0:
                    decision, dkind = 'Arranca corto: alcanza para %s' % _n(can), 'short'
                else:
                    decision, dkind = 'No puede: falta %s' % ', '.join(missing or ['material']), 'no'
            counts[dkind] += 1
            if area_wcs is not None and op['wc'] not in area_wcs:
                continue
            if not self._in_horizon(dinfo, horizon):
                continue
            cli = partners.get(m['cli'] or m['so_partner'], '')
            ov = m['ov'] or m['so'] or ''
            if text and text not in ('%s %s %s %s' % (m['name'], ov, cli, op['wcn'])).upper():
                continue
            if params.get('dk') and dkind != params['dk']:
                continue
            rows.append({
                'key': mid, 'op': m['name'].replace('WH/MO/', ''),
                'kind': 'HIJA' if mid in parents else ('PADRE' if kids_of.get(mid) else ''),
                'prod': F._product_name(self.env['product.product'].browse(m['product_id'])),
                'oper': op['name'], 'ct': op['wcn'], 'op_state': WO_STATE.get(op['state'], op['state']),
                'paso': '%d de %d' % ((nxt_i if nxt_i is not None else len(lst) - 1) + 1, len(lst)),
                'comp': comp, 'need': _n(need) if need != '' else '', 'phys': _n(phys) if phys != '' else '',
                'falta': _n(falta) if falta not in ('', 0, 0.0) else ('0' if falta != '' else ''),
                'dec': decision, 'dk': dkind,
                'due': dinfo['dtxt'], 'when': dinfo['when'], 'due_kind': dinfo['kind'],
                'late': dinfo['late'], 'risk': dinfo['risk'], 'desp': dinfo.get('desp_txt', ''),
                'days': dinfo['days'] if dinfo['days'] is not None else 99999,
                'prio': self._priority(dinfo, m['priority']), 'star': m['priority'] or '0',
                'ov': ov, 'cli': cli,
            })
        rows.sort(key=lambda r: (r['days'], -int(r['star'] or 0), r['op']))
        # Alertas generales
        nodate = sum(1 for mid in mos if F._due_info(dues.get(parents.get(mid)) or dues.get(mid), now)['kind'] == 'none')
        risk = [r for r in rows if r['risk']]
        if risk:
            alerts.append({'k': 'risk', 'tag': 'DESPACHO EN RIESGO', 'o': -1,
                           'title': '%d OP con despacho previsto después del máximo' % len(risk),
                           'txt': ', '.join(r['op'] for r in risk[:12]) + (' …' if len(risk) > 12 else '')})
        if nodate:
            alerts.append({'k': 'nodate', 'tag': 'SIN FECHA', 'o': 900,
                           'title': '%d OP abiertas sin fecha de entrega' % nodate,
                           'txt': 'No se pueden priorizar: falta la fecha de entrega en la OV.'})
        dorm_days = int(self.env['ir.config_parameter'].sudo().get_param('mrp_oee_report.floor_dormant_days', 10) or 10)
        self.env.cr.execute("""
            SELECT count(*) FROM mrp_workorder wo
             WHERE wo.state = 'progress'
               AND COALESCE((SELECT max(p.date_start) FROM mrp_workcenter_productivity p WHERE p.workorder_id = wo.id),
                            wo.date_start, '1900-01-01') < %s""", (now - timedelta(days=dorm_days),))
        ndorm = self.env.cr.fetchone()[0]
        if ndorm:
            alerts.append({'k': 'dorm', 'tag': 'DORMIDAS', 'o': 800,
                           'title': '%d OT en proceso sin registro en más de %d días' % (ndorm, dorm_days),
                           'txt': 'Se listan en la pantalla Horizontal (contador "dormidas").'})
        alerts.sort(key=lambda a: a['o'])
        return {
            'rows': rows[:400], 'total': len(rows), 'cut': len(rows) > 400,
            'counts': counts, 'alerts': alerts[:40], 'n_alerts': len(alerts),
            'areas': [{'key': 'all', 'label': 'Todas'}] + [{'key': a, 'label': l} for a, l in AREAS],
            'updated': F._fmt_dt(now),
        }


class MrpOeeProjects(models.AbstractModel):
    _name = 'mrp.oee.projects'
    _inherit = 'mrp.oee.plan.base'
    _description = 'Pantalla Proyectos: OP padre con sus hijas por OV'

    def _project_rows(self, params):
        F = self._floor
        cols = F._cols()
        now = fields.Datetime.now()
        mos = self._open_mos(cols)
        parents = self._parents(mos)
        ops = self._ops(list(mos))
        dues = F._due_dates(list(mos), cols)
        partners = self._partners([m['cli'] or m['so_partner'] for m in mos.values()])
        self.env['product.product'].browse({m['product_id'] for m in mos.values()}).mapped('name')  # precarga
        kids_of = defaultdict(list)
        for kid, par in parents.items():
            if par in mos:
                kids_of[par].append(kid)
        # Último registro por OP (la OP y sus hijas)
        last_reg = {}
        self.env.cr.execute("""
            SELECT wo.production_id, max(COALESCE(p.date_end, p.date_start))
              FROM mrp_workcenter_productivity p JOIN mrp_workorder wo ON wo.id = p.workorder_id
             WHERE wo.production_id = ANY(%s) GROUP BY wo.production_id""", (list(mos),))
        last_reg = dict(self.env.cr.fetchall())
        text = (params.get('search') or '').strip().upper()
        out = []
        for mid, m in mos.items():
            if mid in parents and parents[mid] in mos:
                continue        # es hija de una OP abierta: va dentro de su padre
            lst = ops.get(mid) or []
            dinfo = F._due_info(dues.get(mid), now)
            buenas = lst[-1]['buenas'] if lst else 0.0
            all_done = bool(lst) and all(o['state'] == 'done' for o in lst)
            closing = all_done or m['state'] == 'to_close'
            fin = max([o['fin'] for o in lst if o['fin']], default=None)
            close_days = int((now - fin).total_seconds() // 86400) if (closing and fin) else None
            if all_done:
                est = 'Por cerrar' + (' hace %d días' % close_days if close_days else '')
            elif any(o['state'] in ('progress', 'done') for o in lst):
                est = 'En proceso'
            else:
                est = 'Por iniciar'
            kids = []
            for kid in sorted(kids_of.get(mid, []), key=lambda k: mos[k]['name']):
                km = mos[kid]
                kl = ops.get(kid) or []
                kb = kl[-1]['buenas'] if kl else 0.0
                kdone = bool(kl) and all(o['state'] == 'done' for o in kl)
                kids.append({'op': km['name'].replace('WH/MO/', ''),
                             'prod': F._product_name(self.env['product.product'].browse(km['product_id'])),
                             'qty': km['qty'], 'buenas': kb,
                             'state': 'ok' if kb >= km['qty'] else ('part' if kb > 0 else 'no'),
                             'st': 'Hecha' if kdone else ('En proceso' if any(o['state'] in ('progress', 'done') for o in kl) else 'Por iniciar')})
            regs = [last_reg.get(mid)] + [last_reg.get(k) for k in kids_of.get(mid, [])]
            regs = [r for r in regs if r]
            last = max(regs) if regs else None
            row = {
                'key': mid, 'op': m['name'].replace('WH/MO/', ''), 'name': m['name'],
                'ov': m['ov'] or m['so'] or (m['origin'] if m['origin'] and not m['origin'].startswith('WH/') else ''),
                'cli': partners.get(m['cli'] or m['so_partner'], ''),
                'prod': F._product_name(self.env['product.product'].browse(m['product_id'])),
                'qty': m['qty'], 'buenas': buenas,
                'pct': min(100, round(100.0 * buenas / m['qty'])) if m['qty'] else 0,
                'due': dinfo['dtxt'], 'when': dinfo['when'], 'due_kind': dinfo['kind'],
                'late': dinfo['late'], 'risk': dinfo['risk'], 'desp': dinfo.get('desp_txt', ''),
                'due_full': F._local(dinfo['date']).strftime('%d/%m/%Y') if dinfo['date'] else '',
                'desp_full': F._local(dues.get(mid, {}).get('desp')).strftime('%d/%m/%Y') if dues.get(mid, {}).get('desp') else '',
                'days': dinfo['days'], 'prio': self._priority(dinfo, m['priority']),
                'star': int(m['priority'] or 0), 'est': est, 'closing': closing,
                'ops': [{'i': i, 'n': o['name'], 'ct': o['wcn'], 'st': WO_STATE.get(o['state'], o['state']),
                         'state': o['state'], 'done': _n(o['buenas'])} for i, o in enumerate(lst, 1)],
                'kids': kids,
                'last': F._ago(last) or 'sin registro',
            }
            if text and text not in ('%s %s %s %s %s' % (row['name'], row['ov'], row['cli'], row['prod'],
                                                         ' '.join(k['op'] for k in kids))).upper():
                continue
            out.append(row)
        out.sort(key=lambda r: (r['prio'], r['days'] if r['days'] is not None else 99999, -r['star'], r['op']))
        return out

    def _filtered(self, rows, flt):
        if flt == 'late':
            return [r for r in rows if r['late']]
        if flt == 'week':
            return [r for r in rows if r['days'] is not None and r['days'] <= 7]
        if flt == 'two':
            return [r for r in rows if r['days'] is not None and r['days'] <= 14]
        if flt == 'close':
            return [r for r in rows if r['closing']]
        if flt == 'nodate':
            return [r for r in rows if r['due_kind'] == 'none']
        return rows

    @api.model
    def get_projects_data(self, params=None):
        params = params or {}
        all_rows = self._project_rows(params)
        rows = self._filtered(all_rows, params.get('filter') or 'all')
        groups, idx = [], {}
        for r in rows:
            k = (r['ov'] or 'Sin OV', r['cli'])
            if k not in idx:
                idx[k] = len(groups)
                groups.append({'key': '%s|%s' % k, 'ov': k[0], 'cli': k[1], 'projects': [],
                               'due': r['due'], 'when': r['when'], 'late': r['late'], 'risk': r['risk'],
                               'due_kind': r['due_kind']})
            groups[idx[k]]['projects'].append(r)
        counts = {
            'all': len(all_rows),
            'late': sum(1 for r in all_rows if r['late']),
            'week': sum(1 for r in all_rows if r['days'] is not None and r['days'] <= 7),
            'two': sum(1 for r in all_rows if r['days'] is not None and r['days'] <= 14),
            'close': sum(1 for r in all_rows if r['closing']),
            'nodate': sum(1 for r in all_rows if r['due_kind'] == 'none'),
        }
        shown = groups[:150]
        return {'groups': shown, 'n_groups': len(groups), 'cut': len(groups) > 150,
                'n_projects': len(rows), 'counts': counts,
                'updated': self._floor._fmt_dt(fields.Datetime.now())}

    def _xlsx_rows(self, params):
        """Filas planas para el Excel: la padre y debajo sus hijas."""
        prio_txt = {1: '1 Vencido', 2: '2 En riesgo', 3: '3 A 7 días o menos', 4: '4 Resto', 5: 'Sin fecha'}
        out = []
        for r in self._filtered(self._project_rows(params), params.get('filter') or 'all'):
            base = [r['ov'], r['cli']]
            out.append(base + [r['name'], 'Padre' if r['kids'] else '', r['prod'], r['qty'], r['buenas'],
                               r['pct'] / 100.0, r['due_full'] if r['due_kind'] == 'max' else '',
                               r['due_full'] if r['due_kind'] == 'prev' else '', r['desp_full'],
                               r['days'] if r['days'] is not None else '', prio_txt[r['prio']], r['est'], r['last']])
            for k in r['kids']:
                out.append(base + ['WH/MO/' + k['op'], 'Hija', k['prod'], k['qty'], k['buenas'],
                                   (k['buenas'] / k['qty']) if k['qty'] else 0, r['due_full'] if r['due_kind'] == 'max' else '',
                                   r['due_full'] if r['due_kind'] == 'prev' else '', '', r['days'] if r['days'] is not None else '',
                                   prio_txt[r['prio']], k['st'], ''])
        return out


class MrpOeeGaps(models.AbstractModel):
    _name = 'mrp.oee.gaps'
    _inherit = 'mrp.oee.plan.base'
    _description = 'Pantalla Huecos: tiempo de turno sin registro'

    def _gap_data(self, params):
        F = self._floor
        cols = F._cols()
        tz = F._tz()
        today = datetime.now(tz).date()
        try:
            df = fields.Date.to_date(params.get('date_from')) or today - timedelta(days=1)
            dt = fields.Date.to_date(params.get('date_to')) or df
        except Exception:
            df = dt = today - timedelta(days=1)
        if dt < df:
            df, dt = dt, df
        if (dt - df).days > 6:
            dt = df + timedelta(days=6)
        min_gap = float(params.get('min_gap') or self.env['ir.config_parameter'].sudo().get_param(
            'mrp_oee_report.gap_min_minutes', 15) or 15)
        areas = F._area_workcenters(cols)
        area = params.get('area') or 'inyectoras'
        wcs = areas.get(area, [])
        if params.get('machines'):
            sel = set(params['machines'])
            wcs = [w for w in wcs if w[0] in sel]
        cal_wcs = defaultdict(list)
        for wid, wname, cal in wcs:
            if cal:
                cal_wcs[cal].append((wid, wname))
        now = fields.Datetime.now()
        wins = self.env['mrp.oee.dashboard']._windows(set(cal_wcs), df, dt)
        # Ventanas planeadas por máquina
        by_wc = defaultdict(list)
        for cal_id, sname, sdate, planned, ws, we in wins:
            if not planned or ws >= now:
                continue
            for wid, wname in cal_wcs[cal_id]:
                by_wc[wid].append((sdate, sname, ws, min(we, now)))
        wc_ids = [w[0] for w in wcs]
        segs = defaultdict(list)
        if by_wc:
            lo = min(w[2] for v in by_wc.values() for w in v)
            hi = max(w[3] for v in by_wc.values() for w in v)
            self.env.cr.execute("""
                SELECT p.workcenter_id, p.date_start, COALESCE(p.date_end, %s), p.loss_type,
                       mp.name
                  FROM mrp_workcenter_productivity p
                  LEFT JOIN mrp_workorder wo ON wo.id = p.workorder_id
                  LEFT JOIN mrp_production mp ON mp.id = wo.production_id
                 WHERE p.workcenter_id = ANY(%s) AND p.date_start < %s
                   AND COALESCE(p.date_end, %s) > %s
                 ORDER BY p.date_start""", (now, wc_ids, hi, now, lo))
            for wid, s, e, lt, mo in self.env.cr.fetchall():
                segs[wid].append((s, e, lt, mo))
        wc_name = {w[0]: w[1] for w in wcs}
        days = []
        gaps = []
        tot_turno = tot_hueco = 0.0
        for d in [df + timedelta(days=i) for i in range((dt - df).days + 1)]:
            rows = []
            dwins = {wid: [w for w in v if w[0] == d] for wid, v in by_wc.items()}
            all_w = [w for v in dwins.values() for w in v]
            if not all_w:
                continue
            ax0 = min(w[2] for w in all_w)
            ax1 = max(w[3] for w in all_w)
            span = max((ax1 - ax0).total_seconds(), 1.0)

            def pos(x):
                return round(100.0 * (min(max(x, ax0), ax1) - ax0).total_seconds() / span, 3)
            for wid in wc_ids:
                wl = sorted(dwins.get(wid, []), key=lambda w: w[2])
                if not wl:
                    continue
                bands, blocks, holes = [], [], []
                mins_turno = mins_hueco = 0.0
                for _d, sname, ws, we in wl:
                    bands.append({'l': pos(ws), 'w': pos(we) - pos(ws), 't': sname})
                    mins_turno += (we - ws).total_seconds() / 60.0
                    # Intervalos registrados dentro de la ventana
                    # Ordenar solo por inicio y fin: con traslapes (dos líneas a la misma
                    # hora) comparar el resto de la tupla falla si una no tiene OP (None).
                    cov = sorted(((max(s, ws), min(e, we), lt, mo) for s, e, lt, mo in segs.get(wid, [])
                                  if s < we and e > ws), key=lambda x: (x[0], x[1]))
                    for s, e, lt, mo in cov:
                        blocks.append({'l': pos(s), 'w': max(pos(e) - pos(s), 0.15),
                                       'k': 'prod' if lt in ('productive', 'performance', 'quality') else 'stop',
                                       't': '%s–%s · %s' % (F._local(s).strftime('%H:%M'), F._local(e).strftime('%H:%M'),
                                                            (mo or '').replace('WH/MO/', 'OP '))})
                    cur = ws
                    for s, e, _lt, _mo in cov:
                        if s > cur:
                            holes.append((cur, s, sname, ws, we))
                        cur = max(cur, e)
                    if cur < we:
                        holes.append((cur, we, sname, ws, we))
                for s, e, sname, ws, we in holes:
                    m = (e - s).total_seconds() / 60.0
                    mins_hueco += m
                    if m >= min_gap:
                        if s == ws and e == we:
                            tag = 'Turno completo sin registro'
                        elif s == ws:
                            tag = 'Inicio del turno'
                        elif e == we:
                            tag = 'Final del turno'
                        else:
                            tag = 'Entre registros'
                        holes_item = {'l': pos(s), 'w': pos(e) - pos(s),
                                      't': '%s–%s · %d min' % (F._local(s).strftime('%H:%M'), F._local(e).strftime('%H:%M'), m)}
                        gaps.append({'key': '%d-%s-%s' % (wid, d, s), 'ct': wc_name[wid], 'fecha': d.strftime('%d/%m'),
                                     'fecha_iso': fields.Date.to_string(d), 'turno': sname,
                                     'desde': F._local(s).strftime('%d/%m %H:%M'), 'hasta': F._local(e).strftime('%d/%m %H:%M'),
                                     'min': round(m), 'tipo': tag, 'hole': holes_item})
                tot_turno += mins_turno
                tot_hueco += mins_hueco
                rows.append({'key': '%d-%s' % (wid, d), 'ct': wc_name[wid], 'bands': bands, 'blocks': blocks,
                             'holes': [g['hole'] for g in gaps if g['ct'] == wc_name[wid] and g['fecha_iso'] == fields.Date.to_string(d)],
                             'pct': round(100.0 * mins_hueco / mins_turno) if mins_turno else 0,
                             'hueco': round(mins_hueco)})
            ticks = []
            t = F._local(ax0).replace(minute=0, second=0, microsecond=0)
            loc1 = F._local(ax1)
            while t <= loc1:
                tu = t.astimezone(pytz.utc).replace(tzinfo=None)
                if tu >= ax0 and t.hour % 2 == 0:
                    ticks.append({'l': pos(tu), 't': t.strftime('%H')})
                t += timedelta(hours=1)
            days.append({'key': fields.Date.to_string(d), 'label': '%s %s' % (DIAS[d.weekday()], d.strftime('%d/%m/%Y')), 'rows': rows,
                         'ticks': ticks})
        gaps.sort(key=lambda g: -g['min'])
        return {
            'days': days, 'gaps': gaps, 'area': area,
            'date_from': fields.Date.to_string(df), 'date_to': fields.Date.to_string(dt),
            'min_gap': min_gap, 'tot_turno': round(tot_turno), 'tot_hueco': round(tot_hueco),
            'pct': round(100.0 * tot_hueco / tot_turno) if tot_turno else 0,
            'areas': [{'key': a, 'label': l} for a, l in AREAS],
            'machines': [{'id': w[0], 'name': w[1]} for w in areas.get(area, [])],
            'updated': F._fmt_dt(now),
        }

    @api.model
    def get_gaps_data(self, params=None):
        data = self._gap_data(params or {})
        data['gaps_shown'] = data['gaps'][:300]
        return data


class MrpOeeClose(models.AbstractModel):
    """Pantalla Por cerrar (1.5.1): OP que se pueden o se deben cerrar.

    Motivos, en orden de prioridad:
    1. Todas las operaciones hechas → cerrar la OP (producir). Si es una hija,
       hasta que se cierre su padre no recibe el material.
    2. La última operación ya cubre lo pedido pero sigue abierta → terminar la
       operación y cerrar.
    3. Operación en proceso sin registro en más de N días (dormida) → revisar:
       terminar con faltante, cancelar o seguir.
    """
    _name = 'mrp.oee.close'
    _inherit = 'mrp.oee.plan.base'
    _description = 'Pantalla Por cerrar'

    def _close_rows(self, params):
        F = self._floor
        cols = F._cols()
        now = fields.Datetime.now()
        mos = self._open_mos(cols)
        ops = self._ops(list(mos))
        parents = self._parents(mos)
        partners = self._partners([m['cli'] or m['so_partner'] for m in mos.values()])
        self.env['product.product'].browse({m['product_id'] for m in mos.values()}).mapped('name')  # precarga
        dorm_days = int(self.env['ir.config_parameter'].sudo().get_param(
            'mrp_oee_report.floor_dormant_days', 10) or 10)
        par_names = {}
        if parents:
            self.env.cr.execute('SELECT id, name FROM mrp_production WHERE id = ANY(%s)', (list(set(parents.values())),))
            par_names = dict(self.env.cr.fetchall())
        area_wcs = self._area_wc(params.get('area'))
        text = (params.get('search') or '').strip().upper()
        out = []
        for mid, m in mos.items():
            lst = ops.get(mid) or []
            if not lst:
                continue
            last_op = lst[-1]
            buenas, qty = last_op['buenas'], m['qty']
            averias = sum(o['averias'] for o in lst)
            lasts = [o['last'] for o in lst if o['last']] + [o['fin'] for o in lst if o['fin']]
            last_act = max(lasts) if lasts else None
            idle = int((now - last_act).total_seconds() // 86400) if last_act else None
            reason = None
            if all(o['state'] == 'done' for o in lst):
                fin = max([o['fin'] for o in lst if o['fin']], default=last_act)
                days = int((now - fin).total_seconds() // 86400) if fin else None
                reason, k, accion = ('Todas las operaciones están hechas', 1,
                                     'Cerrar la OP (Producir)')
            elif last_op['state'] != 'done' and qty and buenas >= qty:
                days = idle
                reason, k, accion = ('La última operación ya cubre lo pedido (%d %%)' % round(100 * buenas / qty), 2,
                                     'Terminar la operación y cerrar la OP')
            else:
                dormant = [o for o in lst if o['state'] == 'progress'
                           and (not o['last'] or (now - o['last']).days > dorm_days)]
                if not dormant:
                    continue
                o = dormant[0]
                days = int((now - o['last']).total_seconds() // 86400) if o['last'] else None
                reason, k, accion = ('%s en proceso sin registro hace %s' % (
                    o['name'], ('%d días' % days) if days is not None else 'siempre'), 3,
                    'Revisar: terminar con faltante, cancelar o seguir')
            wc = last_op['wc']
            if area_wcs is not None and wc not in area_wcs and not any(o['wc'] in area_wcs for o in lst):
                continue
            par = parents.get(mid)
            row = {
                'key': mid, 'op': m['name'].replace('WH/MO/', ''), 'name': m['name'],
                'kind': 'HIJA' if par else '',
                'padre': (par_names.get(par) or '').replace('WH/MO/', ''),
                'prod': F._product_name(self.env['product.product'].browse(m['product_id'])),
                'ov': m['ov'] or m['so'] or (m['origin'] if m['origin'] and not m['origin'].startswith('WH/') else ''),
                'cli': partners.get(m['cli'] or m['so_partner'], ''),
                'qty': qty, 'buenas': buenas, 'averias': averias,
                'pct': round(100 * buenas / qty) if qty else 0,
                'falta': max(qty - buenas, 0.0),
                'motivo': reason, 'k': k, 'accion': accion,
                'dias': days, 'last': F._ago(last_act) or 'sin registro',
                'ct': last_op['wcn'], 'oper': last_op['name'],
                'state': {'confirmed': 'Confirmada', 'progress': 'En progreso', 'to_close': 'Por cerrar'}.get(m['state'], m['state']),
            }
            if text and text not in ('%s %s %s %s %s' % (row['name'], row['ov'], row['cli'], row['prod'], row['ct'])).upper():
                continue
            out.append(row)
        out.sort(key=lambda r: (r['k'], -(r['dias'] if r['dias'] is not None else 99999)))
        return out

    @api.model
    def get_close_data(self, params=None):
        params = params or {}
        rows = self._close_rows(params)
        k = params.get('k')
        counts = {1: 0, 2: 0, 3: 0}
        for r in rows:
            counts[r['k']] += 1
        shown = [r for r in rows if not k or r['k'] == int(k)]
        return {
            'rows': shown[:500], 'total': len(shown), 'cut': len(shown) > 500,
            'counts': {'1': counts[1], '2': counts[2], '3': counts[3], 'all': len(rows)},
            'hijas': sum(1 for r in rows if r['kind'] == 'HIJA' and r['k'] == 1),
            'areas': [{'key': 'all', 'label': 'Todas'}] + [{'key': a, 'label': l} for a, l in AREAS],
            'dorm_days': int(self.env['ir.config_parameter'].sudo().get_param('mrp_oee_report.floor_dormant_days', 10) or 10),
            'updated': self._floor._fmt_dt(fields.Datetime.now()),
        }
