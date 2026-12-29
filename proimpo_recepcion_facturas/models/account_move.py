import logging
from datetime import timedelta

from markupsafe import Markup

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import formatLang

from . import lector

_logger = logging.getLogger(__name__)

ESTADOS = [
    ('cruzada', 'Lista para causar'),
    ('esperando_entrada', 'Esperando entrada'),
    ('diferencia', 'Con diferencia'),
    ('oc_sugerida', 'OC sugerida'),
    ('sin_oc', 'Sin OC'),
    ('proveedor_nuevo', 'Proveedor nuevo'),
    ('otro_nit', 'Facturada a otro NIT'),
    ('duplicada', 'Posible duplicada'),
    ('nota_credito', 'Nota por revisar'),
    ('sin_xml', 'Sin XML'),
    ('autorizada', 'Autorizada sin cruce'),
]
PREFIJO = 'Factura recibida: '


class AccountMove(models.Model):
    _inherit = 'account.move'

    pfr_estado = fields.Selection(ESTADOS, 'Estado de recepción', copy=False, index='btree_not_null', readonly=True)
    pfr_recepcion = fields.Datetime('Recibida', copy=False, readonly=True)
    pfr_fecha_limite = fields.Date('Límite para reclamar', copy=False, readonly=True,
                                   help='Tercer día hábil desde la recepción, descontando fines de semana y festivos de Colombia.')
    pfr_cufe = fields.Char('CUFE recibido', copy=False, index='btree_not_null', readonly=True)
    pfr_oc_texto = fields.Char('OC en la factura', copy=False, readonly=True)
    pfr_ordenes = fields.Char('OC detectadas', copy=False, readonly=True)
    pfr_oc_ids = fields.Many2many('purchase.order', 'pfr_move_purchase_rel', 'move_id', 'order_id', 'OC para cruzar', copy=False)
    pfr_responsable_id = fields.Many2one('res.users', 'Responsable', copy=False, readonly=True)
    pfr_base = fields.Monetary('Base según XML', copy=False, readonly=True)
    pfr_iva = fields.Monetary('Impuestos según XML', copy=False, readonly=True)
    pfr_total = fields.Monetary('Total según XML', copy=False, readonly=True)
    pfr_tiene_iva = fields.Boolean(copy=False, readonly=True)
    pfr_diferencia = fields.Monetary('Diferencia', copy=False, readonly=True, help='Factura menos lo pendiente por facturar en la OC, antes de retenciones.')
    pfr_nota = fields.Char('Detalle de recepción', copy=False, readonly=True)

    # ---------------------------------------------------------------- llegada

    @api.model
    def _pfr_por_cufe(self, cufe, company):
        if not cufe:
            return self.browse()
        return self.search([('pfr_cufe', '=', cufe), ('company_id', '=', company.id), ('state', '!=', 'cancel')], limit=1)

    def _extend_with_attachments(self, attachments, new=False):
        diario = self.journal_id or self.env['account.journal'].browse(self.env.context.get('default_journal_id'))
        # Solo facturas nuevas: arrastrar un archivo a una factura existente sigue igual que siempre.
        if not new or diario.type != 'purchase' or not diario.company_id.pfr_activo:
            return super()._extend_with_attachments(attachments, new=new)
        documentos = []
        for adjunto in attachments:
            if (adjunto.name or '').lower().endswith('.xml'):
                datos = lector.leer_xml(adjunto.raw or b'')
                if datos and datos['tipo'] != 'evento':
                    documentos.append(datos)
        datos = documentos[0] if documentos else None
        ctx = {'pfr_recibida': True}
        if datos:
            ctx['pfr_nit_proveedor'] = datos['nit_proveedor'] or '0'
        # Odoo crearía otra factura por cada PDF adicional: solo recibe el XML y su PDF; los demás quedan como soporte.
        pdfs = attachments.filtered(lambda a: (a.name or '').lower().endswith('.pdf'))
        extras = pdfs[1:]
        resultado = super(AccountMove, self.with_context(**ctx))._extend_with_attachments(attachments - extras, new=new)
        if extras and isinstance(resultado, dict):
            extras.filtered(lambda a: not a.res_id).write({'res_model': self._name, 'res_id': self.id})
            resultado.update({extra: self for extra in extras})
        self.with_context(pfr_nit_proveedor=False)._pfr_registrar(datos)
        if pdfs:
            self.message_main_attachment_id = pdfs[0]
        return resultado

    def _link_bill_origin_to_purchase_orders(self, timeout=10):
        # El cruce estándar compara contra el total de la OC neto de retenciones; aquí se usa el cruce propio.
        if self.env.context.get('pfr_recibida'):
            return self
        return super()._link_bill_origin_to_purchase_orders(timeout=timeout)

    def _autopost_bill(self):
        # La causación siempre la confirma una persona.
        if self.pfr_estado:
            return None
        return super()._autopost_bill()

    def _pfr_registrar(self, datos):
        self.ensure_one()
        ahora = fields.Datetime.now()
        vals = {'pfr_recepcion': ahora, 'pfr_fecha_limite': self._pfr_dias_habiles(fields.Date.context_today(self), 3)}
        if not datos:
            vals['pfr_estado'] = 'sin_xml'
            self.write(vals)
            self._pfr_marcar('sin_xml', 'Llegó sin XML legible. Si es cuenta de cobro, se registra como documento soporte.')
            return
        vals.update({
            'pfr_estado': 'sin_oc',
            'pfr_cufe': datos['cufe'],
            'pfr_oc_texto': datos['campo_oc'],
            'pfr_ordenes': ','.join(datos['ordenes']),
            'pfr_base': datos['base'],
            'pfr_iva': datos['iva'] + datos['otros_impuestos'],
            'pfr_total': datos['total'],
            'pfr_tiene_iva': bool(datos['iva']),
        })
        if not self.ref:
            vals['ref'] = datos['numero']
        self.write(vals)
        nit_propio = self.company_id.vat
        if datos['nit_cliente'] and nit_propio and not lector.nit_coincide(nit_propio, datos['nit_cliente']):
            self._pfr_marcar('otro_nit', f"La factura está a nombre del NIT {datos['nit_cliente']}, no de {self.company_id.name}.")
        elif datos['tipo'] != 'factura':
            self._pfr_marcar('nota_credito', f"Afecta la factura {datos['factura_afectada'] or 'que indique el proveedor'}. Revisar antes de registrar.")
        elif not self.partner_id:
            self._pfr_marcar('proveedor_nuevo', f"{datos['proveedor']} (NIT {datos['nit_proveedor']}) no existe en Odoo. Crear el contacto, elegirlo aquí y pulsar Cruzar con OC.")
        else:
            self._pfr_cruzar()

    @api.model
    def _pfr_dias_habiles(self, fecha, dias):
        while dias:
            fecha += timedelta(days=1)
            if fecha.weekday() < 5 and fecha not in lector.festivos_colombia(fecha.year):
                dias -= 1
        return fecha

    # ----------------------------------------------------------------- cruce

    def _pfr_posible_duplicada(self):
        numero = lector.normalizar_numero(self.ref)
        otras = self.search([
            ('id', '!=', self.id), ('company_id', '=', self.company_id.id), ('state', '!=', 'cancel'),
            ('move_type', '=', self.move_type), ('ref', '!=', False),
            ('commercial_partner_id', '=', self.commercial_partner_id.id),
        ])
        return otras.filtered(lambda m: lector.normalizar_numero(m.ref) == numero)[:1] if numero else otras[:0]

    @api.model
    def _pfr_valor_oc(self, ordenes, campo='pendiente'):
        """Base e impuestos (sin retenciones) de lo pendiente por facturar: lo recibido, o lo pedido."""
        base = iva = 0.0
        for linea in ordenes.order_line.filtered(lambda l: not l.display_type):
            cantidad = linea.qty_to_invoice if campo == 'pendiente' else linea.product_qty - linea.qty_invoiced
            if cantidad <= 0:
                continue
            precio = linea.price_unit * (1 - (linea.discount or 0.0) / 100)
            calculo = linea.taxes_id.compute_all(
                precio, linea.order_id.currency_id, cantidad, product=linea.product_id, partner=linea.order_id.partner_id)
            base += calculo['total_excluded']
            iva += sum(t['amount'] for t in calculo['taxes'] if t['amount'] > 0)
        return base, iva

    def _pfr_compara(self, base, iva):
        """(coincide, diferencia). Acepta la tolerancia en base, impuestos y suma."""
        tolerancia = self.company_id.pfr_tolerancia
        d_base, d_iva = self.pfr_base - base, self.pfr_iva - iva
        diferencia = d_base + d_iva
        if max(abs(d_base), abs(d_iva), abs(diferencia)) <= tolerancia + 0.005:
            return True, diferencia
        # Restaurantes y similares: la OC va por el total pagado, sin impuestos, y la factura no trae IVA.
        if not self.pfr_tiene_iva and not iva and base and abs(self.pfr_total - base) <= tolerancia + 0.005:
            return True, self.pfr_total - base
        return False, diferencia

    def _pfr_plata(self, valor):
        # Lo que llega por correo lo procesa OdooBot, que está en inglés: se fija el formato colombiano.
        idiomas = [codigo for codigo, __ in self.env['res.lang'].get_installed()]
        entorno = self.with_context(lang='es_CO').env if 'es_CO' in idiomas else self.env
        return formatLang(entorno, valor, currency_obj=self.currency_id)

    def _pfr_cruzar(self):
        """Busca la OC y, si los valores coinciden, reemplaza las líneas por las de la OC."""
        self.ensure_one()
        Orden = self.env['purchase.order']
        repetida = self._pfr_posible_duplicada()
        if repetida:
            return self._pfr_marcar('duplicada', f'Ya existe {repetida.ref} de este proveedor ({repetida.name or "borrador"}).')
        ordenes = self.pfr_oc_ids if self.env.context.get('pfr_oc_elegida') or self.pfr_estado in ('diferencia', 'esperando_entrada') else Orden
        nota = ''
        if not ordenes and self.pfr_ordenes:
            halladas = Orden.search([('company_id', '=', self.company_id.id), ('name', 'in', self.pfr_ordenes.split(','))])
            propias = halladas.filtered(lambda o: o.partner_id.commercial_partner_id == self.commercial_partner_id)
            ordenes = propias.filtered(lambda o: o.state in ('purchase', 'done'))
            if propias - ordenes:
                nota = f"La OC {', '.join((propias - ordenes).mapped('name'))} no está confirmada. "
            elif halladas and not propias:
                nota = f"La OC {halladas[0].name} es de otro proveedor ({halladas[0].partner_id.name}). "
            elif not halladas:
                nota = f"La OC {self.pfr_ordenes} no existe. "
        if not ordenes:
            sugeridas = self._pfr_sugerir()
            if len(sugeridas) == 1:
                self.pfr_oc_ids = [Command.set(sugeridas.ids)]
                return self._pfr_marcar('oc_sugerida', f'{nota}El valor coincide con la {sugeridas.name}. Confirmar con Cruzar con OC.', sugeridas.user_id)
            self.pfr_oc_ids = [Command.clear()]
            return self._pfr_marcar('sin_oc', nota + 'Crear la OC con el número de factura en Referencia del proveedor, o indicarla en Recepción y pulsar Cruzar con OC.')
        self.pfr_oc_ids = [Command.set(ordenes.ids)]
        nombres = ', '.join(ordenes.mapped('name'))
        comprador = ordenes[:1].user_id
        if ordenes.partner_id.commercial_partner_id != self.commercial_partner_id:
            return self._pfr_marcar('diferencia', f'La {nombres} es de otro proveedor.', comprador)
        if ordenes.filtered(lambda o: o.state not in ('purchase', 'done')):
            return self._pfr_marcar('diferencia', f'La {nombres} no está confirmada.', comprador)
        if ordenes.currency_id != self.currency_id:
            return self._pfr_marcar('diferencia', f'La {nombres} está en otra moneda.', comprador)
        # Las líneas de esta misma factura no deben contar como ya facturadas.
        if self.invoice_line_ids.purchase_line_id:
            self.invoice_line_ids = [Command.clear()]
        base, iva = self._pfr_valor_oc(ordenes)
        coincide, diferencia = self._pfr_compara(base, iva)
        self.pfr_diferencia = diferencia
        if coincide:
            retencion = self._pfr_traer_lineas(ordenes)
            extra = f' Diferencia aceptada: {self._pfr_plata(diferencia)}.' if abs(diferencia) >= 0.01 else ''
            return self._pfr_marcar('cruzada', f'Coincide con la {nombres}.{extra} {retencion}', self.company_id.pfr_causante_id)
        if base > self.pfr_base:
            cantidades = self._pfr_entrega_parcial(ordenes)
            if cantidades:
                retencion = self._pfr_traer_lineas(ordenes, cantidades)
                self.pfr_diferencia = 0.0
                return self._pfr_marcar(
                    'cruzada', f'Coincide con una parte de lo recibido en la {nombres}; quedan {self._pfr_plata(-diferencia)} por facturar. '
                    f'Verificar productos y cantidades. {retencion}', self.company_id.pfr_causante_id)
        coincide_pedido, __ = self._pfr_compara(*self._pfr_valor_oc(ordenes, 'pedido'))
        if coincide_pedido:
            return self._pfr_marcar('esperando_entrada', f'Coincide con lo pedido en la {nombres}, pero falta registrar la entrada.', comprador, ordenes._pfr_entradas_pendientes())
        pedido = sum(self._pfr_valor_oc(ordenes, 'pedido'))
        if not base and pedido >= self.pfr_base + self.pfr_iva:
            return self._pfr_marcar(
                'esperando_entrada',
                f'La {nombres} no tiene entradas por facturar. Registrar solo lo que trae la factura '
                f'({self._pfr_plata(self.pfr_base + self.pfr_iva)}); en la OC quedan {self._pfr_plata(pedido)} por recibir.', comprador, ordenes._pfr_entradas_pendientes())
        if not base:
            detalle = f'La {nombres} ya está facturada o el valor supera lo pedido.'
        else:
            detalle = (f'Factura {self._pfr_plata(self.pfr_base + self.pfr_iva)}; {nombres} pendiente '
                       f'{self._pfr_plata(base + iva)}; diferencia {self._pfr_plata(diferencia)} (antes de retenciones).')
        # Facturan más de lo recibido, pero no más de lo pedido: puede faltar una entrada, así que también revisa el almacén.
        if base and base + iva < self.pfr_base + self.pfr_iva <= pedido + self.company_id.pfr_tolerancia:
            return self._pfr_marcar('diferencia', detalle + ' Puede faltar registrar una entrada.', comprador,
                                    ordenes._pfr_entradas_pendientes(), incompleta=True)
        return self._pfr_marcar('diferencia', detalle, comprador)

    def _pfr_entrega_parcial(self, ordenes):
        """{línea de OC: cantidad} si cada línea de la factura corresponde sin duda a una línea recibida; si no, None.

        Exige el mismo precio unitario y que la cantidad no supere lo recibido sin facturar. Si varias líneas de la OC
        sirven, decide el nombre del producto; si aun así hay empate, no se cruza y lo resuelve una persona.
        """
        lineas = self.invoice_line_ids.filtered(lambda l: l.display_type == 'product' and l.quantity > 0 and not l.purchase_line_id)
        libres = {l: l.qty_to_invoice for l in ordenes.order_line if not l.display_type and l.qty_to_invoice > 0}
        if not lineas or not libres:
            return None

        def precio(linea):
            return linea.price_unit * (1 - (linea.discount or 0.0) / 100)

        def candidatas(linea):
            valor = linea.price_subtotal / linea.quantity
            return [l for l, libre in libres.items() if libre >= linea.quantity - 0.001 and abs(precio(l) - valor) <= max(0.01, abs(valor) * 0.001)]

        usadas = {}
        for linea in lineas.sorted(lambda l: (len(candidatas(l)), -l.quantity)):
            puntajes = []
            for oc in candidatas(linea):
                propias = lector.palabras(oc.product_id.name) | lector.palabras(oc.product_id.default_code)
                parecido = len(propias & lector.palabras(linea.name)) / len(propias) if propias else 0
                puntos = 2 * parecido + (linea.product_id == oc.product_id) + 0.5 * (abs(libres[oc] - linea.quantity) < 0.001)
                puntajes.append((puntos, oc))
            puntajes.sort(key=lambda p: -p[0])
            if not puntajes:
                return None
            # Empate entre productos distintos: no se adivina.
            if len(puntajes) > 1 and puntajes[0][0] - puntajes[1][0] < 0.05 and puntajes[0][1].product_id != puntajes[1][1].product_id:
                return None
            oc = puntajes[0][1]
            libres[oc] -= linea.quantity
            usadas[oc] = usadas.get(oc, 0.0) + linea.quantity
        base = iva = 0.0
        for oc, cantidad in usadas.items():
            calculo = oc.taxes_id.compute_all(precio(oc), oc.order_id.currency_id, cantidad, product=oc.product_id, partner=oc.order_id.partner_id)
            base += calculo['total_excluded']
            iva += sum(t['amount'] for t in calculo['taxes'] if t['amount'] > 0)
        return usadas if self._pfr_compara(base, iva)[0] else None

    def _pfr_sugerir(self):
        desde = fields.Datetime.now() - timedelta(days=365)
        ordenes = self.env['purchase.order'].search([
            ('company_id', '=', self.company_id.id), ('state', 'in', ('purchase', 'done')),
            ('invoice_status', 'in', ('to invoice', 'no')), ('date_order', '>=', desde),
            ('partner_id', 'child_of', self.commercial_partner_id.id), ('currency_id', '=', self.currency_id.id),
        ], order='date_order desc', limit=200)
        return ordenes.filtered(lambda o: self._pfr_compara(*self._pfr_valor_oc(o, 'pedido'))[0])

    def _pfr_traer_lineas(self, ordenes, cantidades=None):
        """Reemplaza las líneas por las de la OC y devuelve la nota sobre las retenciones."""
        orden = ordenes[:1]
        historial, usadas, faltan = self._pfr_historial_retenciones(), [], False
        with self._get_edi_creation() as factura:
            factura.invoice_line_ids = [Command.clear()]
            factura.write({
                'invoice_origin': ', '.join(ordenes.mapped('name')),
                'fiscal_position_id': orden.fiscal_position_id.id or factura.fiscal_position_id.id,
                'invoice_payment_term_id': orden.payment_term_id.id or factura.invoice_payment_term_id.id,
            })
            comandos = []
            for n, linea in enumerate(ordenes.order_line.filtered(lambda l: not l.display_type and l.qty_to_invoice > 0 and (cantidades is None or l in cantidades)), 1):
                vals = dict(linea._prepare_account_move_line(factura), sequence=n)
                if cantidades is not None:
                    vals['quantity'] = cantidades[linea]
                retenciones, origen = self._pfr_retenciones(linea, self._pfr_linea_anterior(historial, linea.product_id))
                if origen:
                    vals['tax_ids'] = [Command.set((linea.taxes_id.filtered(lambda t: t.amount >= 0) | retenciones).ids)]
                    usadas.append((', '.join(retenciones.mapped('name')) or 'ninguna', origen))
                else:
                    faltan = True
                comandos.append(Command.create(vals))
            factura.invoice_line_ids = comandos
        nota = '; '.join(f'{ret} ({origen})' for ret, origen in dict.fromkeys(usadas))
        nota = f'Retención propuesta: {nota}. ' if nota else ''
        return nota + ('Verificar retenciones: hay líneas sin regla ni historial de este proveedor.' if faltan else 'Revisarla antes de causar.')

    def _pfr_retenciones(self, linea, anterior):
        """(impuestos de retención, de dónde salen). Primero manda el contacto; lo demás sale de la última factura."""
        def activas(impuestos):
            return impuestos.filtered(lambda t: t.active and t.amount < 0 and t.company_id == self.company_id)
        def fuente(impuestos):
            return impuestos.filtered(lambda t: 'RTEFTE' in (t.name or '').upper().replace(' ', ''))
        def ica(impuestos):
            return impuestos.filtered(lambda t: 'ICA' in (t.name or '').upper())
        contacto = self.commercial_partner_id.with_company(self.company_id)
        pasadas = activas(anterior.tax_ids)
        modo, origen = contacto.pfr_rtefte_modo or 'historial', []
        if modo == 'no_aplica':
            rtefte = fuente(pasadas).browse()
        elif modo == 'fija' and contacto.pfr_rtefte_tax_id:
            rtefte = activas(contacto.pfr_rtefte_tax_id)
        elif modo == 'producto' and fuente(activas(linea.product_id.supplier_taxes_id)):
            rtefte = fuente(activas(linea.product_id.supplier_taxes_id))
        else:
            if not anterior or anterior.tax_ids.filtered(lambda t: t.amount < 0 and not t.active):
                return pasadas, ''  # sin regla ni historial utilizable: se deja lo que traiga la OC
            rtefte, modo = fuente(pasadas), 'historial'
        origen.append(f'como en {anterior.move_id.name}' if modo == 'historial' else 'ReteFuente según el contacto' if modo != 'producto' else 'ReteFuente según el producto')
        otras = pasadas - fuente(pasadas)
        # Campo de ReteICA creado por PROIMPO en el contacto; puede no existir en todas las bases.
        reteica = contacto.x_reteica_tax_id if 'x_reteica_tax_id' in contacto._fields else rtefte.browse()
        if activas(reteica):
            otras = otras - ica(otras) | activas(reteica)
            origen.append('ReteICA según el contacto')
        return rtefte | otras, ', '.join(origen)

    def _pfr_historial_retenciones(self):
        """Líneas ya causadas del proveedor, de la más reciente a la más antigua."""
        return self.env['account.move.line'].search([
            ('company_id', '=', self.company_id.id), ('parent_state', '=', 'posted'), ('move_id.move_type', '=', 'in_invoice'),
            ('display_type', '=', 'product'), ('move_id.commercial_partner_id', '=', self.commercial_partner_id.id),
            ('move_id', '!=', self.id), ('date', '>=', fields.Date.context_today(self) - timedelta(days=730)),
        ], order='date desc, id desc', limit=1000)

    @api.model
    def _pfr_linea_anterior(self, historial, producto):
        """Mismo producto; si no, mismo tipo de producto (MP, SERC...); si no, lo último del proveedor."""
        def tipo(p):
            return (p.default_code or '').split('-')[0]
        return (historial.filtered(lambda l: l.product_id == producto)[:1]
                or historial.filtered(lambda l: l.product_id and tipo(l.product_id) == tipo(producto))[:1]
                or historial[:1])

    # ---------------------------------------------------------------- avisos

    def _pfr_marcar(self, estado, nota, responsable=None, entradas=None, incompleta=False):
        self.ensure_one()
        company = self.company_id
        usuario = responsable or company.pfr_excepciones_id or company.pfr_causante_id
        # Si hay una entrada por registrar, avisa al almacén sobre la propia entrada; si es un servicio sin entrada, al comprador.
        almacen = company.pfr_almacen_ids.filtered('active') if entradas else self.env['res.users']
        # Con una entrada incompleta el responsable sigue siendo el comprador y el almacén recibe además su aviso.
        usuario = usuario if incompleta else almacen[:1] or usuario
        if usuario and not usuario.active:
            usuario = company.pfr_excepciones_id or company.pfr_causante_id
        if self.pfr_estado == estado and self.pfr_nota == nota and self.pfr_responsable_id == usuario:
            return estado
        self.write({'pfr_estado': estado, 'pfr_nota': nota, 'pfr_responsable_id': usuario.id})
        self._pfr_cerrar_avisos()
        self.message_post(body=Markup('<b>%s</b>: %s') % (dict(ESTADOS)[estado], nota))
        if almacen:
            for entrada in entradas:
                for persona in almacen:
                    entrada.sudo().activity_schedule(
                        'mail.mail_activity_data_todo', user_id=persona.id,
                        date_deadline=self.pfr_fecha_limite or fields.Date.context_today(self),
                        summary=f"{PREFIJO}{self.ref} {'entrada incompleta' if incompleta else 'sin entrada'}",
                        note=Markup('%s: validar contra la OC y registrar la entrada. <a href="/pfr/factura/%s" target="_blank">Ver factura</a><br/>%s') % (
                            self.partner_id.name, self.id, nota))
        if usuario and (incompleta or not almacen):
            self.activity_schedule(
                'mail.mail_activity_data_todo', user_id=usuario.id,
                date_deadline=self.pfr_fecha_limite or fields.Date.context_today(self),
                summary=PREFIJO + dict(ESTADOS)[estado], note=nota)
        return estado

    def _pfr_cerrar_avisos(self):
        self.activity_ids.filtered(lambda a: (a.summary or '').startswith(PREFIJO)).sudo().unlink()
        for factura in self.filtered('ref'):
            factura.sudo().pfr_oc_ids.picking_ids.activity_ids.filtered(
                lambda a: a.summary in (f'{PREFIJO}{factura.ref} sin entrada', f'{PREFIJO}{factura.ref} entrada incompleta')).unlink()

    # --------------------------------------------------------------- botones

    def action_pfr_cruzar(self):
        if not (self.env.user.has_group('purchase.group_purchase_user') or self.env.user.has_group('account.group_account_invoice')):
            raise UserError('Solo compras o contabilidad pueden cruzar una factura.')
        self.check_access('read')
        # Con sudo: el comprador no tiene permiso para reemplazar líneas contables, pero sí puede confirmar la OC.
        for factura in self.sudo():
            if factura.state != 'draft' or not factura.pfr_estado:
                raise UserError('Solo se cruzan facturas recibidas que estén en borrador.')
            if factura.pfr_estado in ('sin_xml', 'nota_credito', 'otro_nit'):
                raise UserError('Este documento no se cruza con una OC: ' + (factura.pfr_nota or ''))
            if not factura.partner_id:
                raise UserError('Elija primero el proveedor.')
            factura.with_context(pfr_oc_elegida=bool(factura.pfr_oc_ids))._pfr_cruzar()

    def action_pfr_autorizar(self):
        if not self.env.user.has_group('account.group_account_manager'):
            raise UserError('Solo un administrador de contabilidad puede autorizar una factura sin cruce.')
        for factura in self.filtered('pfr_estado'):
            factura._pfr_marcar('autorizada', f'{self.env.user.name} autorizó causar sin cruce. Estaba: {dict(ESTADOS)[factura.pfr_estado]}. Revisar cuentas e impuestos: las líneas no vienen de una OC.', factura.company_id.pfr_causante_id)

    @api.model
    def _pfr_cron_reintentar(self):
        """Vuelve a cruzar las que esperaban la entrada, un ajuste de la OC o que se quitara la repetida."""
        for factura in self.search([('pfr_estado', 'in', ('esperando_entrada', 'diferencia', 'duplicada')), ('state', '=', 'draft'), ('partner_id', '!=', False)]):
            if factura.invoice_line_ids.purchase_line_id:
                continue  # alguien ya la está trabajando a mano
            with self.env.cr.savepoint():
                factura._pfr_cruzar()

    # --------------------------------------------------------------- control

    def _post(self, soft=True):
        for factura in self.filtered(lambda m: m.pfr_estado and m.move_type == 'in_invoice'
                                     and m.pfr_estado not in ('autorizada', 'sin_xml')):
            factura._pfr_validar_publicacion()
        res = super()._post(soft=soft)
        self.filtered('pfr_estado')._pfr_cerrar_avisos()
        return res

    def button_cancel(self):
        liberadas = self._pfr_marcadas_por_repeticion()
        res = super().button_cancel()
        self.filtered('pfr_estado')._pfr_cerrar_avisos()
        liberadas._pfr_liberar()
        return res

    def unlink(self):
        liberadas = self._pfr_marcadas_por_repeticion()
        res = super().unlink()
        liberadas._pfr_liberar()
        return res

    def _pfr_marcadas_por_repeticion(self):
        """Facturas que están en "Posible duplicada" por culpa de estas."""
        compras = self.filtered(lambda m: m.move_type == 'in_invoice' and m.ref and m.commercial_partner_id)
        if not compras:
            return self.browse()
        claves = {(m.company_id.id, m.commercial_partner_id.id, lector.normalizar_numero(m.ref)) for m in compras}
        candidatas = self.sudo().search([
            ('pfr_estado', '=', 'duplicada'), ('state', '=', 'draft'), ('id', 'not in', self.ids),
            ('commercial_partner_id', 'in', compras.commercial_partner_id.ids)])
        return candidatas.filtered(lambda m: (m.company_id.id, m.commercial_partner_id.id, lector.normalizar_numero(m.ref)) in claves)

    def _pfr_liberar(self):
        """Al eliminar o cancelar la repetida, la que queda se revisa de nuevo."""
        for factura in self:
            try:
                with self.env.cr.savepoint():
                    factura._pfr_cruzar()
            except Exception:  # nunca debe impedir eliminar o cancelar la otra
                _logger.exception('Recepción de facturas: no se pudo revisar %s', factura.ref)

    def _pfr_validar_publicacion(self):
        nombre = self.ref or 'la factura'
        if self.pfr_estado in ('duplicada', 'otro_nit', 'proveedor_nuevo'):
            raise UserError(f'{nombre}: {self.pfr_nota}')
        lineas = self.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        if not lineas.purchase_line_id:
            raise UserError(f'{nombre} no está vinculada a una orden de compra. {self.pfr_nota or ""}')
        iva = sum(self.line_ids.filtered(lambda l: l.tax_line_id and l.tax_line_id.amount > 0).mapped('amount_currency'))
        coincide, diferencia = self._pfr_compara(self.amount_untaxed, iva)
        if not coincide:
            raise UserError(f'{nombre} no coincide con el XML del proveedor: diferencia de {self._pfr_plata(diferencia)} antes de retenciones.')
