# -*- coding: utf-8 -*-

import base64
import io
import logging
import re

from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .gae_service import GaeService

_logger = logging.getLogger(__name__)

ENCF_PATTERN = re.compile(r"^E\d{12}$")
# Match el formato que l10n_latam_invoice_document._post escribe en `name`:
# "E45 E450000010100" (prefijo + espacio + e-NCF). Cubre también el e-NCF crudo.
ENCF_NAME_PATTERN = re.compile(r"^(?:E\d{2}\s+)?E\d{12}$")


class AccountMove(models.Model):
    _inherit = "account.move"

    # ------------------------------------------------------------------
    # Override: l10n_latam_document_number stored
    # ------------------------------------------------------------------
    # l10n_latam_invoice_document upstream lo define como computed con
    # store=False, lo que rompe self.search([..., ('l10n_latam_document_number', '=', X)])
    # (usado por el constraint _check_unique_purchase_document_number).
    # Con el filtro en silencio descartado, el constraint encuentra falsos
    # positivos. Forzar store=True hace que el campo sea searchable.
    l10n_latam_document_number = fields.Char(
        string="Document Number",
        copy=False,
        readonly=False,
        store=True,
        index=True,
    )

    # ------------------------------------------------------------------
    # Override: compute preserva e-NCF válido cuando `name` cambia
    # ------------------------------------------------------------------
    # l10n_latam_invoice_document.l10n_latam_document_number tiene un
    # compute con @api.depends('name', ...) que hace
    # `document_number = name.split(" ", 1)[-1]`. Esto provoca dos bugs:
    # 1. Al crear factura via JSON-RPC con name custom (ej. "2026-10088"
    #    del CRM), el compute pisa document_number con ese valor.
    # 2. Tras asignar el e-NCF y restaurar el name custom post-super, el
    #    compute re-dispara y machaca el e-NCF con el name custom.
    # Solución: si ya hay un e-NCF válido (E + 12 dígitos), no recomputar.
    @api.depends("name", "state", "l10n_latam_document_type_id")
    def _compute_l10n_latam_document_number(self):
        keep = self.filtered(
            lambda m: m.l10n_latam_document_number
            and ENCF_PATTERN.match((m.l10n_latam_document_number or "").strip())
        )
        others = self - keep
        if others:
            super(AccountMove, others)._compute_l10n_latam_document_number()

    # ------------------------------------------------------------------
    # Campos GAE
    # ------------------------------------------------------------------

    gae_status = fields.Selection(
        selection=[
            ("pending", "Pendiente"),
            ("sent", "Enviado"),
            ("approved", "Aprobado"),
            ("rejected", "Rechazado"),
            ("contingency", "Contingencia"),
        ],
        string="Estado GAE",
        default="pending",
        readonly=True,
        copy=False,
        tracking=True,
        help="Estado del comprobante en el Gestor de Autorizaciones Electrónicas (GAE) "
             "de la DGII.",
    )
    gae_security_code = fields.Char(
        string="Código de Seguridad",
        readonly=True,
        copy=False,
        help="Código de seguridad devuelto por el GAE tras la firma exitosa del e-CF.",
    )
    gae_sign_url = fields.Char(
        string="URL Consulta DGII",
        readonly=True,
        copy=False,
        help="URL de consulta del comprobante en el portal de la DGII.",
    )
    gae_sign_date = fields.Datetime(
        string="Fecha Firma",
        readonly=True,
        copy=False,
        help="Fecha y hora en que el GAE firmó el comprobante.",
    )
    gae_error_msg = fields.Char(
        string="Error GAE",
        readonly=True,
        copy=False,
        help="Último mensaje de error recibido del GAE.",
    )
    nexprint_l10n_do_ecf_modification_code = fields.Selection(
        selection=[
            ("1", "01 - Anulación de comprobante"),
            ("2", "02 - Corrección de monto"),
            ("3", "03 - Cambio de tipo de comprobante"),
            ("4", "04 - Corrección de datos del comprador"),
            ("5", "05 - Otros"),
        ],
        string="Razón de Modificación (e-CF)",
        copy=False,
        help="Código de razón de modificación requerido para notas de crédito (E34) "
             "y débito (E33) electrónicas.",
    )
    nexprint_l10n_do_ecf_sequence_exp_date = fields.Date(
        string="Vencimiento Secuencia e-CF",
        copy=False,
        help="Fecha de vencimiento de la secuencia fiscal electrónica. "
             "Se usa cuando no está instalado nexprint_l10n_do_accounting.",
    )
    is_ecf_applicable = fields.Boolean(
        string="Aplica e-CF",
        compute="_compute_is_ecf_applicable",
        store=True,
        help="Indica si este comprobante debe ser enviado al GAE como e-CF.",
    )
    gae_request_info = fields.Text(
        string="Payload enviado a GAE",
        readonly=True,
        copy=False,
        help="JSON del último payload enviado al GAE (para debug).",
    )
    gae_response_info = fields.Text(
        string="Respuesta de GAE",
        readonly=True,
        copy=False,
        help="Cuerpo de la última respuesta recibida del GAE (para debug).",
    )
    gae_response_data = fields.Text(
        string="Respuesta GAE (JSON)",
        readonly=True,
        copy=False,
        help="JSON crudo de la última respuesta exitosa del GAE. Se reenvía "
             "íntegro a sistemas downstream (DMAC).",
    )

    # ------------------------------------------------------------------
    # Campos computados
    # ------------------------------------------------------------------

    @api.depends(
        "company_id",
        "company_id.nexprint_l10n_do_ecf_issuer",
        "l10n_latam_document_type_id",
        "l10n_latam_document_type_id.doc_code_prefix",
        "move_type",
    )
    def _compute_is_ecf_applicable(self):
        """
        Un comprobante aplica e-CF cuando:
        1. La empresa está habilitada como emisora de e-CF
           (company.nexprint_l10n_do_ecf_issuer = True).
        2. El tipo de documento es electrónico, es decir su prefijo empieza por 'E'
           seguido de dos dígitos (E31, E32, E33, E34, E41, E43, E44, E45, E46, E47).
        3. El comprobante es del tipo movimiento de factura/reembolso (no entradas
           de diario generales).
        """
        invoice_types = {
            "out_invoice", "out_refund", "in_invoice", "in_refund"
        }
        for move in self:
            is_issuer = move.company_id.nexprint_l10n_do_ecf_issuer
            doc_type = move.l10n_latam_document_type_id
            prefix = (doc_type.doc_code_prefix or "").upper().strip() if doc_type else ""
            is_ecf_doc = (
                prefix.startswith("E")
                and len(prefix) == 3
                and prefix[1:].isdigit()
            )
            is_invoice_type = move.move_type in invoice_types
            move.is_ecf_applicable = bool(is_issuer and is_ecf_doc and is_invoice_type)

    # ------------------------------------------------------------------
    # Hooks de ciclo de vida
    # ------------------------------------------------------------------

    def _post(self, soft=True):
        """Tras confirmar la factura, asigna el e-NCF desde la secuencia
        fiscal (lógica que nexprint_l10n_do_accounting tiene comentada del flujo
        legacy) y dispara el envío a GAE de forma no bloqueante: si GAE
        falla o no responde, la factura queda confirmada en Odoo y el
        error queda en chatter + gae_error_msg."""
        # Capturar el `name` original antes de que upstream
        # (l10n_latam_invoice_document._post) lo reescriba con el formato
        # "Exx E<12digitos>". Lo necesitamos para decidir, en el bloque
        # post-super, si restauramos un name custom (CRM/JSON-RPC) o
        # asignamos la secuencia interna.
        original_names = {m.id: m.name for m in self}

        # Filtro: asignar e-NCF cuando el document_number está vacío
        # O cuando no luce como e-NCF (E + 12 dígitos). Este último caso
        # cubre integraciones externas (CRM vía JSON-RPC) que pasan `name`
        # arbitrario; el compute upstream de l10n_latam_invoice_document
        # copia ese `name` a l10n_latam_document_number.
        for move in self.filtered(
            lambda m: m.is_ecf_applicable
            and not (m.l10n_latam_document_number
                     and ENCF_PATTERN.match((m.l10n_latam_document_number or "").strip()))
        ):
            seq = move.l10n_do_fiscal_sequence_id
            doc_type_id = move.l10n_latam_document_type_id.id
            # Re-buscar secuencia activa cuando:
            # (a) no hay ninguna asignada (tipos autoemitidos in_invoice E41/E43/E47),
            # (b) la cacheada está stale (cancelled/depleted/expired): el compute
            #     upstream `_compute_l10n_do_fiscal_sequence` hace `continue` si no
            #     encuentra activa, dejando la referencia anterior intacta.
            # (c) la cacheada apunta a un fiscal_type distinto del document_type
            #     actual del move: ocurre si el partner/tax_payer_type cambia en
            #     draft entre dos pases del compute — éste hace `continue` cuando
            #     no halla secuencia del nuevo tipo, dejando la del tipo previo.
            #     Sin esta verificación, get_fiscal_number() produciría un e-NCF
            #     con prefijo (ej. E44) que no coincide con ecfType (ej. 31).
            mismatch = bool(seq) and seq.fiscal_type_id.id != doc_type_id
            if not seq or seq.state != "active" or mismatch:
                domain = [
                    ("company_id", "=", move.company_id.id),
                    ("fiscal_type_id", "=", doc_type_id),
                    ("state", "=", "active"),
                ]
                if move.invoice_date:
                    domain.append(("expiration_date", ">=", move.invoice_date))
                fresh_seq = self.env["account.fiscal.sequence"].search(
                    domain, order="expiration_date, id desc", limit=1,
                )
                if fresh_seq and fresh_seq != seq:
                    _logger.info(
                        "e-CF | Reasignando secuencia '%s' (state=%s, "
                        "fiscal_type=%s) a '%s' (fiscal_type=%s) para move "
                        "id=%s (doc_type=%s) — motivo=%s",
                        seq.name if seq else None,
                        seq.state if seq else None,
                        seq.fiscal_type_id.doc_code_prefix if seq else None,
                        fresh_seq.name,
                        fresh_seq.fiscal_type_id.doc_code_prefix,
                        move.id,
                        move.l10n_latam_document_type_id.doc_code_prefix,
                        "mismatch" if mismatch else "stale/missing",
                    )
                    move.l10n_do_fiscal_sequence_id = fresh_seq.id
                    seq = fresh_seq
                elif fresh_seq:
                    seq = fresh_seq
                elif mismatch:
                    # Sin secuencia válida del tipo correcto, NO consumir la
                    # secuencia stale del tipo previo: fallaría la validación
                    # DGII (prefijo del e-NCF ≠ ecfType).
                    raise UserError(_(
                        "La factura tiene tipo de documento '%s' pero la "
                        "secuencia fiscal asignada ('%s') es de tipo '%s'. "
                        "No hay secuencia activa para '%s' en la empresa '%s'. "
                        "Configura una en Contabilidad → Configuración → "
                        "Secuencias Fiscales antes de confirmar."
                    ) % (
                        move.l10n_latam_document_type_id.doc_code_prefix,
                        seq.name,
                        seq.fiscal_type_id.doc_code_prefix,
                        move.l10n_latam_document_type_id.doc_code_prefix,
                        move.company_id.name,
                    ))
            if not seq:
                raise UserError(_(
                    "No hay secuencia fiscal activa para el tipo '%s' en la "
                    "empresa '%s'. Configura una en Contabilidad → "
                    "Configuración → Secuencias Fiscales."
                ) % (
                    move.l10n_latam_document_type_id.display_name,
                    move.company_id.name,
                ))
            _logger.info(
                "e-CF | Asignando NCF a factura id=%s desde secuencia '%s' "
                "(state=%s, remaining=%s)",
                move.id, seq.name, seq.state, seq.sequence_remaining,
            )
            if seq.state != "active":
                raise UserError(_(
                    "La secuencia fiscal '%s' no está activa (estado: %s). "
                    "No se puede asignar un e-NCF."
                ) % (seq.name, seq.state))
            if seq.sequence_remaining <= 0:
                raise UserError(_(
                    "La secuencia fiscal '%s' está agotada. "
                    "Configura una nueva secuencia o expande el rango."
                ) % seq.name)
            document_number = seq.get_fiscal_number()
            move.l10n_latam_document_number = document_number
            _logger.info(
                "e-CF | NCF %s asignado a factura id=%s",
                document_number, move.id,
            )

        res = super()._post(soft=soft)

        # Restaurar 'name' después de que upstream lo pisara con el e-NCF.
        # Solo aplica cuando NOSOTROS emitimos el e-NCF (señal:
        # l10n_do_fiscal_sequence_id): ventas (E31/E32/E33/E34) y compras
        # autoemitidas (E41/E43/E47). En facturas de proveedor sin
        # fiscal_sequence_id el e-NCF lo ingresa el usuario y no tocamos name.
        #
        # Decisión:
        # - Si el name original era "/" (default Odoo) o vacío, usar la
        #   secuencia interna del journal (INV/2026/00001).
        # - Si el name original era custom (ej. CRM via JSON-RPC pasó
        #   "2026-10086"), restaurarlo para preservar la trazabilidad
        #   con el sistema externo.
        for move in self.filtered(
            lambda m: m.is_ecf_applicable and m.l10n_do_fiscal_sequence_id
        ):
            current = (move.name or "").strip()
            # Solo intervenir si upstream pisó name con el e-NCF formateado.
            if not (current and ENCF_NAME_PATTERN.match(current)):
                continue
            original = (original_names.get(move.id) or "").strip()
            if not original or original == "/":
                seq = self._nexprint_l10n_do_ecf_get_internal_sequence(move.journal_id)
                new_name = self._nexprint_l10n_do_ecf_next_internal_name(seq, move.journal_id)
            else:
                new_name = original
            _logger.info(
                "e-CF | Renombrando move id=%s: '%s' → '%s' "
                "(e-NCF queda en l10n_latam_document_number='%s')",
                move.id, move.name, new_name, move.l10n_latam_document_number,
            )
            move.name = new_name

        # El envío a GAE lo hace _cron_send_pending para evitar bloquear
        # la confirmación y eliminar race conditions sobre la misma fila.
        # La factura queda en gae_status='pending' y el cron la recoge.
        return res

    @api.model
    def _nexprint_l10n_do_ecf_get_internal_sequence(self, journal):
        """Obtiene (o crea) el ir.sequence interno por journal usado para
        poblar account.move.name en facturas e-CF, manteniéndolo separado
        del e-NCF (l10n_latam_document_number)."""
        code = "nexprint_l10n_do_ecf.internal.{}".format(journal.id)
        Sequence = self.env["ir.sequence"].sudo()
        seq = Sequence.search([("code", "=", code)], limit=1)
        if not seq:
            seq = Sequence.create({
                "name": "Sec. interna e-CF - {}".format(journal.name),
                "code": code,
                "prefix": "{}/%(year)s/".format(journal.code or "INV"),
                "padding": 5,
                "implementation": "standard",
                "company_id": journal.company_id.id,
            })
        return seq

    @api.model
    def _nexprint_l10n_do_ecf_next_internal_name(self, seq, journal):
        """Devuelve el siguiente name interno disponible para `journal`.

        Si seq.next_by_id() colisiona con un asiento existente del journal
        (ej. nombres legacy "INV/2026/00001" generados por _set_next_sequence
        nativo de Odoo antes de que existiera nuestra secuencia), bumpea
        seq.number_next_actual al MAX(número usado) + 1 y reintenta.

        Race-safe: SELECT FOR UPDATE sobre la fila de ir_sequence serializa
        el check+bump entre _post concurrentes.
        """
        Move = self.env["account.move"].sudo()
        for _ in range(5):
            self.env.cr.execute(
                "SELECT id FROM ir_sequence WHERE id=%s FOR UPDATE",
                (seq.id,),
            )
            candidate = seq.next_by_id()
            collision = Move.search_count([
                ("name", "=", candidate),
                ("journal_id", "=", journal.id),
            ])
            if not collision:
                return candidate
            # Extraer prefijo y sufijo concretos del candidato para escanear
            # el MAX usado y saltar todo el rango legacy de una vez.
            m = re.match(r"^(.*?)(\d+)(.*)$", candidate)
            if not m:
                _logger.warning(
                    "e-CF | Candidato '%s' sin formato numérico esperado; "
                    "no se puede bumpear secuencia.", candidate,
                )
                continue
            prefix, _digits, suffix = m.group(1), m.group(2), m.group(3)
            self.env.cr.execute(
                """
                SELECT name FROM account_move
                WHERE journal_id = %s AND name ~ %s
                ORDER BY LENGTH(name) DESC, name DESC LIMIT 1
                """,
                (
                    journal.id,
                    "^" + re.escape(prefix) + r"\d+" + re.escape(suffix) + "$",
                ),
            )
            row = self.env.cr.fetchone()
            if not row:
                continue
            existing_max_match = re.match(
                "^" + re.escape(prefix) + r"(\d+)" + re.escape(suffix) + "$",
                row[0],
            )
            if not existing_max_match:
                continue
            existing_max = int(existing_max_match.group(1))
            _logger.info(
                "e-CF | Colisión '%s' en journal id=%s; bumpeando "
                "ir_sequence id=%s a number_next_actual=%s",
                candidate, journal.id, seq.id, existing_max + 1,
            )
            seq.sudo().write({"number_next_actual": existing_max + 1})
        raise UserError(_(
            "No se pudo generar un nombre interno disponible para el journal "
            "'%s' tras 5 intentos. Revisa la secuencia "
            "'nexprint_l10n_do_ecf.internal.%d' en Configuración → Técnico → "
            "Secuencias y los asientos existentes con el mismo prefijo."
        ) % (journal.name, journal.id))

    @api.model
    def _cron_send_pending(self):
        """Envía a GAE las facturas en estado pendiente. Cada envío corre
        en su propio savepoint para que un fallo aislado no detenga la cola.
        Pensado para ser invocado por ir.cron cada minuto."""
        pending = self.search([
            ("is_ecf_applicable", "=", True),
            ("state", "=", "posted"),
            ("gae_status", "=", "pending"),
            ("l10n_latam_document_number", "!=", False),
        ], limit=50)
        for move in pending:
            try:
                with self.env.cr.savepoint():
                    move.action_send_to_gae()
            except Exception as e:
                _logger.warning(
                    "GAE | Envío de pendiente falló para %s: %s",
                    move.l10n_latam_document_number, e,
                )

    @api.model
    def _cron_check_gae_status(self):
        """Recorre comprobantes con e-CF en estado 'sent' o 'contingency' y
        consulta su estado real en GAE. Pensado para ser invocado por
        ir.cron cada 15 minutos."""
        pending = self.search([
            ("is_ecf_applicable", "=", True),
            ("gae_status", "in", ("sent", "contingency")),
        ], limit=200)
        for move in pending:
            try:
                move.action_check_gae_status()
            except Exception as e:
                _logger.warning(
                    "GAE | Polling de estado falló para %s: %s",
                    move.l10n_latam_document_number, e,
                )

    # ------------------------------------------------------------------
    # Acciones de botón
    # ------------------------------------------------------------------

    def action_send_to_gae(self):
        """
        Envía el comprobante al GAE de la DGII.
        Actualiza los campos gae_* según la respuesta.
        Puede ser llamado desde el botón "Enviar a DGII (eCF)".
        """
        self.ensure_one()

        if not self.is_ecf_applicable:
            raise UserError(
                _("Este comprobante no aplica para envío electrónico (e-CF).")
            )
        if self.state != "posted":
            raise UserError(
                _("Solo se pueden enviar al GAE comprobantes confirmados (publicados).")
            )
        if not self.l10n_latam_document_number:
            raise UserError(
                _("El comprobante no tiene número de documento fiscal asignado.")
            )
        if not ENCF_PATTERN.match(self.l10n_latam_document_number):
            raise UserError(_(
                "El número '%s' no es un e-NCF válido.\n\n"
                "Formato esperado: E + 2 dígitos tipo + 10 dígitos secuencia "
                "(ej: E310000000001 — 13 caracteres).\n\n"
                "Verifica que exista una secuencia fiscal activa para este "
                "tipo de documento en Contabilidad → Configuración → "
                "Secuencias Fiscales, y que esté asignada a la factura."
            ) % self.l10n_latam_document_number)

        service = GaeService(self.company_id)

        try:
            result = service.send_invoice(self)
        except UserError as e:
            # Guardamos el error para que quede visible en la vista
            self.write({
                "gae_status": "rejected",
                "gae_error_msg": str(e.args[0])[:512] if e.args else "Error desconocido",
            })
            raise

        except Exception as e:
            _logger.exception(
                "GAE | Error inesperado al enviar e-CF %s",
                self.l10n_latam_document_number,
            )
            self.write({
                "gae_status": "rejected",
                "gae_error_msg": str(e)[:512],
            })
            raise UserError(
                _("Error inesperado al enviar el comprobante al GAE: %s") % str(e)
            )

        # Parsear fecha de firma
        sign_date = False
        raw_date = result.get("date", "")
        if raw_date:
            try:
                from datetime import datetime
                # El GAE puede devolver distintos formatos; intentamos los más comunes
                for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
                    try:
                        sign_date = datetime.strptime(raw_date[:26], fmt)
                        break
                    except ValueError:
                        continue
            except Exception:
                _logger.warning("GAE | No se pudo parsear la fecha de firma: %s", raw_date)

        write_vals = {
            "gae_status": "sent",
            "gae_error_msg": False,
        }
        # Persistir JSON crudo de la respuesta GAE para forward a DMAC.
        if service.last_response_data is not None:
            try:
                import json as _json
                write_vals["gae_response_data"] = _json.dumps(
                    service.last_response_data, ensure_ascii=False
                )
            except Exception:
                _logger.warning("GAE | No se pudo serializar last_response_data")
        self.write(write_vals)

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("e-CF Enviado"),
                "message": _(
                    "El comprobante %s fue enviado al GAE. "
                    "GAE procesa en lote — use 'Verificar Estado GAE' para obtener el resultado."
                ) % self.l10n_latam_document_number,
                "type": "success",
                "sticky": False,
            },
        }

    def action_check_gae_status(self):
        """
        Consulta el estado actual del comprobante en el GAE.
        Actualiza gae_status según la respuesta.
        """
        self.ensure_one()

        if not self.is_ecf_applicable:
            raise UserError(
                _("Este comprobante no aplica para consulta de estado e-CF.")
            )
        if not self.l10n_latam_document_number:
            raise UserError(
                _("El comprobante no tiene número de documento fiscal asignado.")
            )

        service = GaeService(self.company_id)
        rnc = self.company_id.vat or ""
        ecf = self.l10n_latam_document_number

        # 1. Consultar estado de procesamiento batch (GetInvoiceStatus)
        log_req_parts = []
        log_res_parts = []
        try:
            status_data = service.get_invoice_status(rnc, ecf)
        except UserError as e:
            log_req_parts.append("--- GetInvoiceStatus ---\n" + (service.last_request or ""))
            log_res_parts.append("--- GetInvoiceStatus ---\n" + (service.last_response or ""))
            self.write({
                "gae_error_msg": str(e.args[0])[:512] if e.args else "Error",
                "gae_request_info": "\n\n".join(log_req_parts),
                "gae_response_info": "\n\n".join(log_res_parts),
            })
            raise
        except Exception as e:
            _logger.exception("GAE | Error inesperado al consultar estado de e-CF %s", ecf)
            raise UserError(
                _("Error inesperado al consultar estado en el GAE: %s") % str(e)
            )

        log_req_parts.append("--- GetInvoiceStatus ---\n" + (service.last_request or ""))
        log_res_parts.append("--- GetInvoiceStatus ---\n" + (service.last_response or ""))

        # Mapeo de estados posibles del GAE a valores internos
        gae_state_raw = (
            str(
                status_data.get("status") or status_data.get("Status")
                or status_data.get("estado") or ""
            )
            .lower()
            .strip()
        )
        status_map = {
            "aceptado": "approved",
            "aceptado condicional": "approved",
            "aprobado": "approved",
            "approved": "approved",
            "accepted": "approved",
            "rechazado": "rejected",
            "rejected": "rejected",
            "enviado": "sent",
            "sent": "sent",
            "en proceso": "sent",
            "in progress": "sent",
            "contingencia": "contingency",
            "contingency": "contingency",
            "pendiente": "pending",
            "pending": "pending",
        }
        new_status = status_map.get(gae_state_raw, self.gae_status)
        write_vals = {"gae_status": new_status, "gae_error_msg": False}

        # Si fue rechazado, capturar detalle del error desde 'details'
        if new_status == "rejected":
            details = status_data.get("details") or []
            if details and isinstance(details, list):
                error_msgs = [str(d.get("description") or d.get("message") or d) for d in details]
                write_vals["gae_error_msg"] = "; ".join(error_msgs)[:512]

        # 2. Si fue aprobado, obtener timbre (GetInvoiceInfo → code, url, date)
        if new_status == "approved":
            try:
                info = service.get_invoice_info(rnc, ecf)
                if info.get("code"):
                    write_vals["gae_security_code"] = info["code"]
                if info.get("url"):
                    write_vals["gae_sign_url"] = info["url"]
                raw_date = info.get("date", "")
                if raw_date:
                    from datetime import datetime
                    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
                        try:
                            write_vals["gae_sign_date"] = datetime.strptime(raw_date[:26], fmt)
                            break
                        except ValueError:
                            continue
                # Persistir JSON crudo de GetInvoiceInfo para forward a DMAC.
                if service.last_response_data is not None:
                    try:
                        import json as _json
                        write_vals["gae_response_data"] = _json.dumps(
                            service.last_response_data, ensure_ascii=False
                        )
                    except Exception:
                        _logger.warning("GAE | No se pudo serializar last_response_data")
            except Exception:
                _logger.warning(
                    "GAE | No se pudo obtener timbre del e-CF %s aprobado", ecf
                )
            log_req_parts.append("--- GetInvoiceInfo ---\n" + (service.last_request or ""))
            log_res_parts.append("--- GetInvoiceInfo ---\n" + (service.last_response or ""))

        write_vals["gae_request_info"] = "\n\n".join(log_req_parts)
        write_vals["gae_response_info"] = "\n\n".join(log_res_parts)
        self.write(write_vals)

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Estado GAE"),
                "message": _(
                    "Estado del e-CF %s en el GAE: %s"
                ) % (ecf, new_status.upper()),
                "type": "info" if new_status != "rejected" else "danger",
                "sticky": new_status == "rejected",
            },
        }

    # ------------------------------------------------------------------
    # Reporte impreso
    # ------------------------------------------------------------------

    def _get_gae_qr_code_src(self):
        """Genera el QR code de la URL DGII como data URI (PNG base64)."""
        self.ensure_one()
        if not self.gae_sign_url:
            return ""
        try:
            import qrcode
            qr = qrcode.QRCode(version=None, box_size=4, border=2)
            qr.add_data(self.gae_sign_url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            b64 = base64.b64encode(buf.getvalue()).decode()
            return "data:image/png;base64," + b64
        except Exception:
            _logger.warning(
                "GAE | No se pudo generar QR para %s",
                self.l10n_latam_document_number,
            )
            return ""
