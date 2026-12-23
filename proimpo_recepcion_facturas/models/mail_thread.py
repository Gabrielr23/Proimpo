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
        rutas = []
        for ruta in routes or ():
            diario = self._pfr_diario(ruta)
            if not diario or self._pfr_preparar_correo(diario, message_dict):
                rutas.append(ruta)
        if routes and not rutas:
            return False
        return super()._message_route_process(message, message_dict, rutas)

    @api.model
    def _pfr_preparar_correo(self, diario, message_dict):
        """Separa los ZIP y decide si el correo debe crear una factura."""
        asunto = message_dict.get('subject') or ''
        adjuntos, archivos = [], []
        for adjunto in message_dict.get('attachments') or []:
            contenido = adjunto.content.encode() if isinstance(adjunto.content, str) else adjunto.content
            nombre = adjunto.fname or ''
            nuevos = lector.abrir_zip(contenido) if lector.es_zip(nombre, contenido) else []
            if nuevos:
                archivos += nuevos
                adjuntos += [self._Attachment(n, c, {}) for n, c in nuevos]
            elif nombre.lower().endswith(('.xml', '.pdf')):
                archivos.append((nombre, contenido))
                adjuntos.append(adjunto)
            elif nombre.lower().endswith(('.zip', '.rar', '.7z')):
                # No se pudo abrir: se crea el borrador "Sin XML" para que alguien lo revise.
                archivos.append((nombre, contenido))
                adjuntos.append(adjunto)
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
            _logger.info('Recepción de facturas: correo omitido (%s): %s', motivo, asunto)
            return False
        message_dict['attachments'] = adjuntos  # sin logos ni ZIP: una sola copia de cada archivo
        return True
