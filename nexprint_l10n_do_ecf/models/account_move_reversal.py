# -*- coding: utf-8 -*-

from odoo import api, fields, models


class AccountMoveReversal(models.TransientModel):
    _inherit = "account.move.reversal"

    nexprint_l10n_do_ecf_modification_code = fields.Selection(
        selection=[
            ("1", "01 - Anulación de comprobante"),
            ("2", "02 - Corrección de monto"),
            ("3", "03 - Cambio de tipo de comprobante"),
            ("4", "04 - Corrección de datos del comprador"),
            ("5", "05 - Otros"),
        ],
        string="Razón de Modificación (e-CF)",
    )
    nexprint_l10n_do_ecf_required = fields.Boolean(
        compute="_compute_nexprint_l10n_do_ecf_required",
    )

    @api.depends("move_ids", "move_ids.is_ecf_applicable")
    def _compute_nexprint_l10n_do_ecf_required(self):
        for wiz in self:
            wiz.nexprint_l10n_do_ecf_required = any(
                m.is_ecf_applicable for m in wiz.move_ids
            )

    def reverse_moves(self, is_modify=False):
        res = super().reverse_moves(is_modify=is_modify)
        if self.nexprint_l10n_do_ecf_modification_code and self.new_move_ids:
            self.new_move_ids.write({
                "nexprint_l10n_do_ecf_modification_code": self.nexprint_l10n_do_ecf_modification_code,
            })
        return res
