# -*- coding: utf-8 -*-

from odoo import api, models
from odoo.exceptions import ValidationError
from odoo.tools.translate import _


class AccountFiscalSequence(models.Model):
    _inherit = "account.fiscal.sequence"

    @api.constrains(
        "sequence_start", "sequence_end", "state", "fiscal_type_id", "company_id",
    )
    def _validate_sequence_range(self):
        """Override: quita la validación que busca un l10n_latam_document_number
        coincidente en account.move. Esa búsqueda generaba falsos positivos por
        inconsistencias históricas del flujo legacy (facturas con name de un
        tipo y NCF de otro) y bloqueaba la creación/edición de secuencias
        legítimas. Mantiene las validaciones de rango y solapamiento."""
        for rec in self.filtered(lambda s: s.state != "cancelled"):
            if any(v <= 0 for v in (rec.sequence_start, rec.sequence_end)):
                raise ValidationError(_("Sequence values must be greater than zero."))
            if rec.sequence_start >= rec.sequence_end:
                raise ValidationError(_("End sequence must be greater than start sequence."))
            domain = [
                ("sequence_start", ">=", rec.sequence_start),
                ("sequence_end", "<=", rec.sequence_end),
                ("fiscal_type_id", "=", rec.fiscal_type_id.id),
                ("state", "in", ("active", "queue")),
                ("company_id", "=", rec.company_id.id),
            ]
            if rec.search_count(domain) > 1:
                raise ValidationError(_("You cannot use another Fiscal Sequence range."))
