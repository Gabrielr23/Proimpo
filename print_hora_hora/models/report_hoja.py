# -*- coding: utf-8 -*-
import re

from odoo import api, models

CODIGO = re.compile(r'^\s*([A-Za-z]{1,6}\s?\d{1,3})\s*[-·.:]?\s+(.*)$')


def separar_codigo(nombre):
    """'I12 Golpes / Rayones' -> ('I12', 'Golpes / Rayones')."""
    nombre = (nombre or '').strip()
    m = CODIGO.match(nombre)
    if m:
        return m.group(1).replace(' ', '').upper(), m.group(2).strip()
    return '', nombre


def _clave(codigo):
    m = re.match(r'([A-Z]+)(\d+)', codigo or '')
    return (m.group(1), int(m.group(2))) if m else ('~', 0)


class ReportHojaHora(models.AbstractModel):
    """Arma lo que imprime cada hoja. Las averías y las paradas salen del
    catálogo de Odoo según el tipo del centro de trabajo; las horas de los
    tres turnos, del calendario del CT."""
    _name = 'report.print_hora_hora.report_hoja'
    _description = "Hoja hora a hora (PDF)"

    @api.model
    def _catalogo(self, tipo):
        averias = []
        for cat in self.env['mrp.averia.categoria'].sudo().search(
                [('tipo_centro_trabajo', '=', tipo)]):
            codigo, texto = separar_codigo(cat.name)
            averias.append((codigo, texto))
        averias.sort(key=lambda a: (_clave(a[0]), a[1]))

        Loss = self.env['mrp.workcenter.productivity.loss'].sudo()
        campo_autorizada = 'oee_authorized_stop' if 'oee_authorized_stop' in Loss._fields else 'es_programada'
        planeadas, paradas = [], []
        for loss in Loss.search([('tipo_centro_trabajo', '=', tipo)], order='sequence, name'):
            codigo, texto = separar_codigo(loss.name)
            if loss[campo_autorizada]:
                planeadas.append(texto if not codigo else '%s %s' % (codigo, texto))
            else:
                paradas.append((codigo, texto))
        planeadas = [('A%s' % i, t) for i, t in enumerate(planeadas, start=1)]
        paradas.sort(key=lambda p: (_clave(p[0]), p[1]))
        return averias, planeadas, paradas

    @api.model
    def _datos_hoja(self, hoja, cache):
        wc = hoja.workcenter_id
        tipo = hoja.tipo_centro_trabajo or wc.tipo_centro_trabajo
        if tipo not in cache:
            cache[tipo] = self._catalogo(tipo)
        averias, planeadas, paradas = cache[tipo]
        param = self.env['ir.config_parameter'].sudo()
        op = ''
        producto = ''
        if hoja.production_id:
            op = ''.join(ch for ch in (hoja.production_id.name or '').split('/')[-1] if ch.isdigit())
            producto = hoja.production_id.product_id.display_name or ''
        fecha = hoja.fecha
        # Alto de las filas para usar toda la hoja carta sin pasarse:
        # más alto = más espacio para escribir. Entre 5,5 y 8 mm.
        alto_av = max(5.5, min(8.0, 140.0 / max(len(averias), 1)))
        alto_par = max(5.5, min(8.0, 170.0 / max(len(planeadas) + len(paradas), 1)))
        return {
            'alto_av': '%.1fmm' % alto_av,
            'alto_par': '%.1fmm' % alto_par,
            'ct': wc.name,
            'numero': hoja.name,
            'copia': hoja.impresiones > 1,
            'reserva': hoja.es_reserva,
            'turno': hoja.turno or '',
            'dia': fecha.strftime('%d') if fecha else '',
            'mes': fecha.strftime('%m') if fecha else '',
            'anio': (fecha or hoja.impresa_el or hoja.create_date).strftime('%Y'),
            'op': list(op[-5:].rjust(5)) if op else [''] * 5,
            'operacion': hoja.workorder_id.name or '',
            'producto': producto,
            'filas_horas': wc._hh_filas_horas(),
            'averias': averias,
            'planeadas': planeadas,
            'paradas': paradas,
            'contador': param.get_param('print_hora_hora.mostrar_contador', 'True') == 'True',
            'peso_purga': tipo in ('inyectoras', 'sopladoras'),
            'qr': param.get_param('print_hora_hora.mostrar_qr', 'True') == 'True',
        }

    @api.model
    def _get_report_values(self, docids, data=None):
        hojas = self.env['mrp.hoja.hora'].browse(docids)
        cache = {}
        datos = {hoja.id: self._datos_hoja(hoja, cache) for hoja in hojas}
        return {
            'doc_ids': docids,
            'doc_model': 'mrp.hoja.hora',
            'docs': hojas,
            'datos': datos,
        }
