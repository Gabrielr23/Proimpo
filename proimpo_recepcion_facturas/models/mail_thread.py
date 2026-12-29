import logging
import re

from odoo import api, fields, models

from . import lector

_logger = logging.getLogger(__name__)
ASUNTO_EVENTO = re.compile(r'^\s*((re|rv|fwd?|reenv)\s*:\s*)*(evento\s*;|acuse de recibo|recibo del bien|aceptaci[oó]n (expresa|t[aá]cita)|reclamo\s*;)', re.I)


class MailThread(models.AbstractModel):
    _inherit = 'mail.thread'

    @api.model
    def _pfr_diario(self, ruta):
        """Diario de compras al que apunta la ruta, si la recepción está activa en su compañía."""
        modelo, registro, valores = ruta[0], ruta[1], ruta[2] or {}
        if modelo != 'account.move' or registro or not valores.get('journal_id'):
            return self.env['account.journal']
        diario = self.env['account.journal'].sudo().browse(valores['journal_id'])
        return diario.filtered(lambda d: d.type == 'purchase' and d.company_id.pfr_activo)

    @api.model
    def _detect_loop_sender(self, message, message_dict, routes):
        # Odoo ignora a un remitente que envía más de 20 correos en 2 horas. Los facturadores (Siigo, Siesa, Carvajal)
        # usan un solo remitente para muchos proveedores, así que ese límite haría perder facturas.
        if routes and all(self._pfr_diario(r) for r in routes):
            return False
        return super()._detect_loop_sender(message, message_dict, routes)

    @api.model
    def _message_route_process(self, message, message_dict, routes):
        recibidas = [r for r in routes or () if self._pfr_diario(r)]
        if not recibidas:
            return super()._message_route_process(message, message_dict, routes)
        resultado = False
        normales = [r for r in routes if r not in recibidas]
        if normales:
            resultado = super()._message_route_process(message, dict(message_dict), normales)
        for ruta in recibidas:
            diario = self._pfr_diario(ruta)
            # Un correo puede traer varias facturas: cada una se procesa como si hubiera llegado sola.
            for archivos in self._pfr_separar_correo(message_dict):
                if self._pfr_omitir(diario, archivos, message_dict.get('subject') or ''):
                    continue
                parte = dict(message_dict, attachments=[self._Attachment(n, c, {}) for n, c in archivos])
                resultado = super()._message_route_process(message, parte, [ruta]) or resultado
        return resultado

    @api.model
    def _pfr_separar_correo(self, message_dict):
        """Lista de documentos del correo; cada uno es [(nombre, bytes)]. Descarta logos y otros archivos."""
        grupos, sueltos = [], []
        for adjunto in message_dict.get('attachments') or []:
            contenido = adjunto.content.encode() if isinstance(adjunto.content, str) else adjunto.content
            nombre = adjunto.fname or ''
            nuevos = lector.abrir_zip(contenido) if lector.es_zip(nombre, contenido) else []
            if nuevos:
                grupos += lector.separar_facturas(nuevos)
            elif nombre.lower().endswith(('.xml', '.pdf')):
                sueltos.append((nombre, contenido))
            elif nombre.lower().endswith(('.zip', '.rar', '.7z')):
                # No se pudo abrir: se crea el borrador "Sin XML" para que alguien lo revise.
                grupos.append([(nombre, contenido)])
        if any(lector.leer_xml(c) for n, c in sueltos if n.lower().endswith('.xml')) or not grupos:
            grupos += lector.separar_facturas(sueltos)
        else:
            grupos[0] += sueltos  # PDF adicionales al ZIP: quedan como soporte de la factura
        return grupos or [[]]

    @api.model
    def _pfr_omitir(self, diario, archivos, asunto):
        """Motivo para no crear una factura con estos archivos, o False."""
        accion, datos = lector.revisar_archivos(archivos, diario.company_id.vat)
        motivo = False
        if accion in ('evento', 'propia') or ASUNTO_EVENTO.match(asunto):
            motivo = 'evento de factura de venta'
        elif not archivos:
            motivo = 'sin XML, PDF ni ZIP'
        elif accion == 'factura':
            repetida = self.env['account.move'].sudo()._pfr_por_cufe(datos['cufe'], diario.company_id)
            if repetida:
                motivo = 'factura ya recibida'
                repetida.message_post(body=f'Este documento llegó de nuevo por correo ({fields.Date.context_today(repetida).strftime("%d-%m-%Y")}). No se creó otro.')
        if motivo:
            _logger.info('Recepción de facturas: documento omitido (%s): %s', motivo, asunto)
        return motivo
