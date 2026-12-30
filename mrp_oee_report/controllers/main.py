# -*- coding: utf-8 -*-
"""Descargas a Excel de las pantallas Proyectos y Huecos (1.5.0). Solo lectura."""
import io

import pytz
import json
from datetime import datetime

from odoo import http
from odoo.http import content_disposition, request
from odoo.tools.misc import xlsxwriter


class OeeXlsx(http.Controller):

    def _book(self, title, headers, rows, widths, pct_cols=(), num_cols=()):
        out = io.BytesIO()
        wb = xlsxwriter.Workbook(out, {'in_memory': True})
        ws = wb.add_worksheet(title[:31])
        h = wb.add_format({'bold': True, 'font_color': '#FFFFFF', 'bg_color': '#1F3A5F',
                           'text_wrap': True, 'valign': 'top', 'border': 1})
        t = wb.add_format({'bold': True, 'font_size': 13})
        num = wb.add_format({'num_format': '#,##0'})
        pct = wb.add_format({'num_format': '0%'})
        ws.write(0, 0, '%s · generado %s' % (title, self._now().strftime('%d/%m/%Y %H:%M')), t)
        for c, (name, w) in enumerate(zip(headers, widths)):
            ws.write(1, c, name, h)
            ws.set_column(c, c, w)
        for r, row in enumerate(rows, start=2):
            for c, v in enumerate(row):
                fmt = pct if c in pct_cols else (num if c in num_cols else None)
                ws.write(r, c, v, fmt) if fmt else ws.write(r, c, v)
        ws.freeze_panes(2, 0)
        if rows:
            ws.autofilter(1, 0, len(rows) + 1, len(headers) - 1)
        wb.close()
        return out.getvalue()

    def _now(self):
        tz = pytz.timezone(request.env.user.tz or 'America/Bogota')
        return datetime.now(pytz.utc).astimezone(tz)

    def _send(self, data, filename):
        return request.make_response(data, headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
        ])

    @http.route('/mrp_oee_report/xlsx/projects', type='http', auth='user')
    def projects(self, params='{}', **kw):
        p = json.loads(params or '{}')
        rows = request.env['mrp.oee.projects']._xlsx_rows(p)
        headers = ['OV', 'Cliente', 'OP (WH)', 'Padre / hija', 'Producto', 'Cantidad', 'Buenas', 'Avance',
                   'Despachar a más tardar', 'Prevista (sin fecha prometida)', 'Despacho previsto',
                   'Días restantes', 'Prioridad', 'Estado', 'Último registro']
        data = self._book('Proyectos', headers, rows,
                          [12, 30, 18, 10, 40, 10, 10, 8, 12, 12, 12, 9, 16, 18, 14],
                          pct_cols=(7,), num_cols=(5, 6))
        return self._send(data, 'proyectos_%s.xlsx' % self._now().strftime('%Y%m%d_%H%M'))

    @http.route('/mrp_oee_report/xlsx/gaps', type='http', auth='user')
    def gaps(self, params='{}', **kw):
        p = json.loads(params or '{}')
        d = request.env['mrp.oee.gaps']._gap_data(p)
        rows = [[g['ct'], g['fecha'], g['turno'], g['desde'], g['hasta'], g['min'], g['tipo']] for g in d['gaps']]
        headers = ['Máquina', 'Fecha', 'Turno', 'Desde', 'Hasta', 'Minutos sin registro', 'Dónde']
        data = self._book('Huecos de registro %s a %s' % (d['date_from'], d['date_to']), headers, rows,
                          [34, 9, 22, 13, 13, 12, 26], num_cols=(5,))
        return self._send(data, 'huecos_registro_%s_%s.xlsx' % (d['date_from'], d['date_to']))

    @http.route('/mrp_oee_report/xlsx/close', type='http', auth='user')
    def close(self, params='{}', **kw):
        p = json.loads(params or '{}')
        rows = request.env['mrp.oee.close']._close_rows(p)
        if p.get('k'):
            rows = [r for r in rows if r['k'] == int(p['k'])]
        data = self._book('OP por cerrar', [
            'OP', 'Hija de', 'Producto', 'OV', 'Cliente', 'Cantidad', 'Buenas', 'Avance', 'Falta', 'Averías',
            'Motivo', 'Acción', 'Días', 'Última actividad', 'Última operación', 'Máquina', 'Estado OP'],
            [[r['name'], r['padre'], r['prod'], r['ov'], r['cli'], r['qty'], r['buenas'], r['pct'] / 100.0,
              r['falta'], r['averias'], r['motivo'], r['accion'], r['dias'] if r['dias'] is not None else '',
              r['last'], r['oper'], r['ct'], r['state']] for r in rows],
            [16, 10, 38, 12, 28, 10, 10, 8, 9, 9, 40, 34, 7, 14, 28, 26, 12],
            pct_cols=(7,), num_cols=(5, 6, 8, 9))
        return self._send(data, 'op_por_cerrar_%s.xlsx' % self._now().strftime('%Y%m%d_%H%M'))
