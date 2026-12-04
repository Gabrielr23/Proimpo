# -*- coding: utf-8 -*-
import logging

from lxml import etree

from odoo import models

_logger = logging.getLogger(__name__)

# Código DIAN del tributo ReteICA (tabla de tributos del anexo técnico).
RETEICA_CODE = '07'


def _ln(name):
    """XPath que ignora el prefijo/namespace (cac:, cbc:, etc.)."""
    return "*[local-name()='%s']" % name


class AccountMove(models.Model):
    _inherit = 'account.move'

    # ------------------------------------------------------------------
    # Punto de enganche: el XML que l10n_co_edi genera para Carvajal
    # ------------------------------------------------------------------
    def _l10n_co_edi_generate_xml(self):
        xml = super()._l10n_co_edi_generate_xml()
        if len(self) == 1 and self._proimpo_es_documento_soporte():
            xml = self._proimpo_quitar_reteica_xml(xml)
        return xml

    # ------------------------------------------------------------------
    # Auxiliares
    # ------------------------------------------------------------------
    def _proimpo_es_documento_soporte(self):
        """Documento soporte o su nota de ajuste (facturas de proveedor
        enviadas por facturación electrónica)."""
        self.ensure_one()
        if self.country_code != 'CO':
            return False
        if self.move_type not in ('in_invoice', 'in_refund'):
            return False
        # Si el diario tiene la marca de documento soporte, se respeta;
        # si el campo no existe en esta versión, toda compra enviada por EDI
        # es documento soporte.
        marca = getattr(self.journal_id, 'l10n_co_edi_is_support_document', None)
        return True if marca is None else bool(marca)

    def _proimpo_quitar_reteica_xml(self, xml):
        """Elimina los TaxSubtotal de ReteICA (código 07) de todos los
        WithholdingTaxTotal (encabezado y líneas). Si el grupo queda vacío
        se elimina completo; si no, se recalcula su TaxAmount."""
        if not xml:
            return xml

        es_bytes = isinstance(xml, bytes)
        data = xml if es_bytes else str(xml).encode('utf-8')
        data = data.strip()
        tenia_declaracion = data.startswith(b'<?xml')

        try:
            root = etree.fromstring(data, etree.XMLParser(remove_blank_text=False))
        except etree.XMLSyntaxError:
            _logger.exception("PROIMPO ReteICA: no se pudo leer el XML de %s; "
                              "se envía sin modificar.", self.display_name)
            return xml

        eliminados = 0
        for grupo in root.xpath("//" + _ln('WithholdingTaxTotal')):
            subtotales = grupo.xpath("./" + _ln('TaxSubtotal'))
            reteica = [
                st for st in subtotales
                if st.xpath("string(./%s/%s/%s)" % (
                    _ln('TaxCategory'), _ln('TaxScheme'), _ln('ID'))).strip() == RETEICA_CODE
            ]
            if not reteica:
                continue

            eliminados += len(reteica)
            if len(reteica) == len(subtotales):
                grupo.getparent().remove(grupo)
                continue

            for st in reteica:
                grupo.remove(st)
            total_nodo = grupo.xpath("./" + _ln('TaxAmount'))
            if total_nodo:
                restante = sum(
                    float(st.xpath("string(./%s)" % _ln('TaxAmount')) or 0.0)
                    for st in grupo.xpath("./" + _ln('TaxSubtotal'))
                )
                total_nodo[0].text = '%.2f' % restante

        if not eliminados:
            return xml

        _logger.info("PROIMPO ReteICA: %s subtotal(es) de ReteICA retirados del XML de %s.",
                     eliminados, self.display_name)
        salida = etree.tostring(root, xml_declaration=tenia_declaracion, encoding='UTF-8')
        return salida if es_bytes else salida.decode('utf-8')
