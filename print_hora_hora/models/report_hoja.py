# -*- coding: utf-8 -*-
import base64
import json
import logging
import re

from odoo import api, models

_logger = logging.getLogger(__name__)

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
        """Listas (código, nombre, id) del catálogo de Odoo para el tipo de CT.
        Un motivo sin código recibe X1, X2… para que cada fila tenga un
        código único (la IA devuelve códigos, no nombres)."""
        averias = []
        for cat in self.env['mrp.averia.categoria'].sudo().search(
                [('tipo_centro_trabajo', '=', tipo)]):
            codigo, texto = separar_codigo(cat.name)
            averias.append((codigo, texto, cat.id))
        averias.sort(key=lambda a: (_clave(a[0]), a[1]))

        Loss = self.env['mrp.workcenter.productivity.loss'].sudo()
        campo_autorizada = 'oee_authorized_stop' if 'oee_authorized_stop' in Loss._fields else 'es_programada'
        planeadas, paradas = [], []
        for loss in Loss.search([('tipo_centro_trabajo', '=', tipo)], order='sequence, name'):
            codigo, texto = separar_codigo(loss.name)
            if loss[campo_autorizada]:
                planeadas.append((texto if not codigo else '%s %s' % (codigo, texto), loss.id))
            else:
                paradas.append((codigo, texto, loss.id))
        planeadas = [('A%s' % i, t, i_d) for i, (t, i_d) in enumerate(planeadas, start=1)]
        paradas.sort(key=lambda p: (not p[0], _clave(p[0]), p[1]))
        sin_codigo = 0
        for i, (codigo, texto, i_d) in enumerate(paradas):
            if not codigo:
                sin_codigo += 1
                paradas[i] = ('X%s' % sin_codigo, texto, i_d)
        for i, (codigo, texto, i_d) in enumerate(averias):
            if not codigo:
                sin_codigo += 1
                averias[i] = ('X%s' % sin_codigo, texto, i_d)
        return averias, planeadas, paradas

    @api.model
    def _qr(self, valor):
        """QR como imagen incrustada (data URI). No depende de que
        wkhtmltopdf alcance /report/barcode por red."""
        try:
            png = self.env['ir.actions.report'].barcode('QR', valor, width=240, height=240)
            return 'data:image/png;base64,%s' % base64.b64encode(png).decode()
        except Exception:  # sin librería de QR: la hoja sale sin QR
            _logger.warning("No se pudo generar el QR de %s", valor, exc_info=True)
            return ''

    @api.model
    def _num(self, valor):
        """6614.0 -> '6.614' (miles con punto, como en planta)."""
        return '{:,.0f}'.format(valor).replace(',', '.')

    @api.model
    def _und_hora(self, wo):
        """Unidades por hora del estándar de Odoo: capacidad del CT (por
        producto) x 60 / minutos por ciclo de la operación, con la eficiencia
        del CT. 0 si la operación no tiene ciclo."""
        op = wo.operation_id
        ciclo = op.time_cycle if op else 0.0
        if not ciclo:
            return 0.0
        wc = wo.workcenter_id
        capacidad = wc._get_capacity(wo.product_id) or 1.0
        eficiencia = (wc.time_efficiency or 100.0) / 100.0
        return capacidad * 60.0 / ciclo * eficiencia

    @api.model
    def _metas(self, hoja):
        """Cantidad a producir, und/hora y und/turno. Solo si la hoja tiene
        OP; en hojas sin OP salen en blanco."""
        mo = hoja.production_id
        if not mo:
            return '', '', ''
        cantidad = self._num(mo.product_qty)
        wo = hoja.workorder_id
        if not wo:
            wo = mo.workorder_ids.filtered(lambda w: w.workcenter_id == hoja.workcenter_id)[:1]
        und_hora = self._und_hora(wo) if wo else 0.0
        if not und_hora:
            return cantidad, '', ''
        und_turno = ''
        if hoja.turno:
            inicio, fin = hoja.workcenter_id._hh_turnos().get(int(hoja.turno), (0.0, 0.0))
            horas = (fin - inicio) % 24
            if horas:
                und_turno = self._num(und_hora * horas)
        return cantidad, self._num(und_hora), und_turno

    @api.model
    def _datos_hoja(self, hoja, cache):
        wc = hoja.workcenter_id
        tipo = hoja.tipo_centro_trabajo or wc.tipo_centro_trabajo
        mapa = {}
        if hoja.mapa_codigos:
            try:
                mapa = json.loads(hoja.mapa_codigos)
            except ValueError:
                mapa = {}
        if mapa:
            averias = [tuple(x) for x in mapa.get('averias', [])]
            planeadas = [tuple(x) for x in mapa.get('planeadas', [])]
            paradas = [tuple(x) for x in mapa.get('paradas', [])]
        else:
            if tipo not in cache:
                cache[tipo] = self._catalogo(tipo)
            averias, planeadas, paradas = cache[tipo]
            # v2 (1.6.1): guarda también las horas de cada columna, tal como
            # salen impresas, para que la app no las tome del calendario de
            # hoy (puede haber cambiado desde que se imprimió la hoja).
            filas = wc._hh_filas_horas()
            mapa = {
                'v': 2, 'tipo': tipo,
                'turnos': {str(n): list(ini_fin) for n, ini_fin in wc._hh_turnos().items()},
                'columnas': {str(i): etiquetas for i, (_t, etiquetas) in enumerate(filas, start=1)},
                'averias': averias, 'planeadas': planeadas, 'paradas': paradas,
            }
            hoja.sudo().mapa_codigos = json.dumps(mapa, ensure_ascii=False)
        param = self.env['ir.config_parameter'].sudo()
        op = ''
        bo = ''
        producto = ''
        if hoja.production_id:
            ultimo = (hoja.production_id.name or '').split('/')[-1]
            # WH/MO/48079-002: 48079 es la OP y 002 el parcial (backorder).
            base, _guion, parcial = ultimo.partition('-')
            op = ''.join(ch for ch in base if ch.isdigit())
            bo = ''.join(ch for ch in parcial if ch.isdigit())
            producto = hoja.production_id.product_id.display_name or ''
        fecha = hoja.fecha
        cantidad, und_hora, und_turno = self._metas(hoja)
        mostrar_qr = param.get_param('print_hora_hora.mostrar_qr', 'True') == 'True'
        # Alto de las filas para usar toda la hoja carta sin pasarse (1.8.1: 4 mm
        # menos en cada cara; cada cara mide 263 mm y lo que sobre se corta, nunca pasa a otra hoja):
        # más alto = más espacio para escribir. Entre 5,5 y 8 mm.
        alto_av = max(4.6, min(8.0, 142.0 / max(len(averias), 1)))
        # 1.6.0: el reverso suma Total del turno y, en CID, los parámetros de setup.
        espacio = 156.0 - (8.0 + 11.0 * len(self.SETUP_CAMPOS.get(tipo, [])) if self.SETUP_CAMPOS.get(tipo) else 0.0)
        alto_par = max(5.0, min(8.0, espacio / max(len(planeadas) + len(paradas), 1)))
        return {
            'alto_av': '%.1fmm' % alto_av,
            # Códigos largos (CID01, PSL01) no caben en 7 mm y se parten en dos renglones.
            'ancho_cod': 7 if max([len(x[0]) for x in averias + planeadas + paradas] or [0]) <= 3 else 11,
            'alto_par': '%.1fmm' % alto_par,
            # Cajitas de hora: tan altas como deje la fila (máx. 6 mm).
            'alto_cc': '%.1fmm' % max(4.4, min(6.0, alto_par - 1.0)),
            # Observaciones: 22 mm más lo que sobre del reverso.
            'alto_obs': '%.0fmm' % (22.0 + max(0.0, espacio - alto_par * max(len(planeadas) + len(paradas), 1))
                                     + (0.0 if (wc.hh_tipo_operacion == 'automatica' or tipo in ('inyectoras', 'sopladoras')) else 6.0)),
            'ancho_fin': 4.5 if max([len(x[0]) for x in planeadas + paradas] or [0]) <= 3 else 8.5,
            'ancho_nom': 63 - (7 if max([len(x[0]) for x in averias + planeadas + paradas] or [0]) <= 3 else 11)
                         - (4.5 if max([len(x[0]) for x in planeadas + paradas] or [0]) <= 3 else 8.5),
            'ct': wc.name,
            'numero': hoja.name,
            'tipo_nombre': dict(hoja._fields['tipo_centro_trabajo']._description_selection(self.env)).get(tipo, '') or '',
            'turno': hoja.turno or '',
            'dia': fecha.strftime('%d') if fecha else '',
            'mes': fecha.strftime('%m') if fecha else '',
            # Sin fecha, el año escogido al imprimir (actual o siguiente, 23-12-2026).
            'anio': fecha.strftime('%Y') if fecha else (str(hoja.anio) if hoja.anio else ''),
            'hoja_id': hoja.id,
            'op': list(op[-5:].rjust(5)) if op else [''] * 5,
            'bo': list(bo[-3:].rjust(3, '0')) if bo else [''] * 3,
            'operacion': hoja.workorder_id.name or '',
            'producto': producto,
            'cantidad': cantidad,
            'und_hora': und_hora,
            'und_turno': und_turno,
            # Reimpresión: las horas guardadas en el mapa (v2); hojas v1, las de hoy.
            'filas_horas': ([("Turno %s" % n, mapa['columnas'][str(n)]) for n in (1, 2, 3)]
                            if mapa.get('columnas') else wc._hh_filas_horas()),
            'averias': averias,
            'planeadas': planeadas,
            'paradas': paradas,
            'contador': wc.hh_tipo_operacion == 'automatica',
            'setup_campos': self.SETUP_CAMPOS.get(tipo, []),
            'peso_purga': tipo in ('inyectoras', 'sopladoras'),
            'qr_f': self._qr('%s-F' % hoja.name) if mostrar_qr else '',
            'qr_r': self._qr('%s-R' % hoja.name) if mostrar_qr else '',
        }

    # Parámetros de configuración que se anotan al hacer el setup, por tipo de
    # centro (prototipo 15-12: CID). Más adelante salen de la ficha técnica.
    SETUP_CAMPOS = {
        # Una lista por renglón. El segundo renglón son los campos que
        # los operarios de CID escribían a mano (pedido del 21-12).
        'cid': [
            ["Perfil asignado", "Resolución", "Altura eje Z", "Pasos de impresión",
             "Metros", "H/F sellado", "H/F cortado"],
            ["1er paso · W =", "1er paso · V =", "2do paso · W =", "2do paso · V ="],
        ],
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

