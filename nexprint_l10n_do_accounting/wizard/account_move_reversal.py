from odoo import models, api, fields, _
from odoo.exceptions import UserError
import logging
_logger = logging.getLogger(__name__)


class AccountMoveReversal(models.TransientModel):
    _inherit = "account.move.reversal"

    # Los campos l10n_latam_* (use_documents, document_type_id,
    # available_document_type_ids, document_number, manual_document_number)
    # y sus computes ya los define l10n_latam_invoice_document en Odoo 17.
    # No se redefinen aquí para no romper la consistencia store/compute_sudo.

    l10n_latam_country_code = fields.Char(
        related="company_id.l10n_do_country_code",
        help="Technical field used to hide/show fields regarding the localization",
    )

    nexprint_l10n_do_ecf_modification_code = fields.Selection(
        selection=lambda self: self.env[
            "account.move"
        ]._get_nexprint_l10n_do_ecf_modification_code(),
        string="e-CF Modification Code",
        copy=False,
    )
    is_ecf_invoice = fields.Boolean(
        string="Is Electronic Invoice",
    )

    @api.model
    def default_get(self, fields_list):
        res = super(AccountMoveReversal, self).default_get(fields_list)
        move_ids = (
            self.env["account.move"].browse(self.env.context["active_ids"])
            if self.env.context.get("active_model") == "account.move"
            else self.env["account.move"]
        )
        move_ids_use_document = move_ids.filtered(
            lambda move: move.l10n_latam_use_documents
            and move.company_id.l10n_do_country_code == "DO"
        )

        if len(move_ids_use_document) > 1:
            raise UserError(
                _(
                    "You cannot create Credit Notes from multiple "
                    "documents at a time."
                )
            )
        if move_ids_use_document:
            res["is_ecf_invoice"] = move_ids_use_document[0].is_ecf_invoice

        res["nexprint_l10n_do_ecf_modification_code"] = "1"
        return res

    def _prepare_default_reversal(self, move):
        """ Set the DO specific values in the new reversal move taking into
        account the ones selected in the wizard """
        res = super()._prepare_default_reversal(move)
        res.update({
            'l10n_do_origin_ncf': move.l10n_latam_document_number,
            'nexprint_l10n_do_ecf_modification_code': self.nexprint_l10n_do_ecf_modification_code,
        })
        return res
