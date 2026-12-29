from markupsafe import Markup

from odoo import models
from odoo.exceptions import UserError

from . import lector


class AccountJournal(models.Model):
    _inherit = 'account.journal'

    def _create_document_from_attachment(self, attachment_ids):
        """Carga manual: cada ZIP se separa en XML y PDF y produce una sola factura."""
        diario = self or self.browse(self.env.context.get('default_journal_id'))
        if diario.type != 'purchase' or not diario.company_id.pfr_activo:
            return super()._create_document_from_attachment(attachment_ids)
        Adjunto = self.env['ir.attachment']
        Factura = self.env['account.move']
        facturas, normales, omitidos = Factura, [], []
        pendientes = Adjunto.browse(attachment_ids)
        # Un ZIP con varias facturas se reparte en un archivo por factura.
        for adjunto in pendientes:
            if lector.es_zip(adjunto.name, adjunto.raw or b''):
                grupos = lector.separar_facturas(lector.abrir_zip(adjunto.raw))
                if len(grupos) > 1:
                    pendientes = pendientes - adjunto + Adjunto.create([
                        {'name': f'{n}_{adjunto.name}', 'raw': lector.hacer_zip(g)} for n, g in enumerate(grupos, 1)])
                    adjunto.unlink()
        for adjunto in pendientes:
            contenido = adjunto.raw or b''
            if lector.es_zip(adjunto.name, contenido):
                archivos = lector.abrir_zip(contenido)
            elif adjunto.name.lower().endswith('.xml'):
                archivos = [(adjunto.name, contenido)]
            else:
                normales.append(adjunto.id)
                continue
            accion, datos = lector.revisar_archivos(archivos, diario.company_id.vat)
            if accion == 'sin_xml':
                normales.append(adjunto.id)
                continue
            if accion in ('evento', 'propia'):
                omitidos.append(f'{adjunto.name}: es un evento o documento de una factura de venta')
                continue
            repetida = Factura._pfr_por_cufe(datos['cufe'], diario.company_id)
            if repetida:
                omitidos.append(f"{adjunto.name}: la factura {datos['numero']} ya está registrada")
                continue
            xml = next(a for a in archivos if a[0].lower().endswith('.xml') and lector.leer_xml(a[1]))
            nuevo_xml = Adjunto.create({'name': xml[0], 'raw': xml[1]})
            factura = super()._create_document_from_attachment(nuevo_xml.ids)
            pdfs = Adjunto.create([
                {'name': n, 'raw': c, 'res_model': 'account.move', 'res_id': factura[:1].id}
                for n, c in archivos if n.lower().endswith('.pdf')])
            if pdfs:
                factura[:1].with_context(no_new_invoice=True).message_post(attachment_ids=pdfs.ids)
                factura[:1].message_main_attachment_id = pdfs[0]
            facturas |= factura
            adjunto.unlink()  # el contenido ya quedó en el XML y el PDF
        if normales:
            facturas |= super()._create_document_from_attachment(normales)
        if omitidos and not facturas:
            raise UserError('No se creó ninguna factura:\n- ' + '\n- '.join(omitidos))
        if omitidos:
            facturas[:1].message_post(body=Markup('Archivos omitidos en esta carga:<br/>%s') % Markup('<br/>').join(omitidos))
        return facturas
