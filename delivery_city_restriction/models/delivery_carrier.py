from odoo import _, api, fields, models


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    city_ids = fields.Many2many(
        comodel_name='res.city',
        relation='delivery_carrier_city_rel',
        column1='carrier_id',
        column2='city_id',
        string='Municipios',
        help="Si se definen, el método solo está disponible para direcciones cuyo municipio "
             "(ciudad del maestro) esté en esta lista. Vacío: sin restricción por municipio.",
    )
    city_count = fields.Integer(string='Nº de municipios', compute='_compute_city_count')
    city_overlap_warning = fields.Text(
        string='Aviso de municipios repetidos',
        compute='_compute_city_overlap_warning',
    )

    # -------------------------------------------------------------------------
    # Computes
    # -------------------------------------------------------------------------

    @api.depends('city_ids')
    def _compute_city_count(self):
        for carrier in self:
            carrier.city_count = len(carrier.city_ids)

    def _get_city_overlap_domain(self):
        """Dominio de los métodos que compiten con este por los mismos municipios:
        activos, de la misma compañía (o sin compañía) y, si existe el campo
        website_id (website_sale instalado), del mismo sitio o de todos los sitios."""
        self.ensure_one()
        domain = [('city_ids', 'in', self.city_ids.ids)]
        if self.company_id:
            domain.append(('company_id', 'in', [False, self.company_id.id]))
        if self._origin.id:
            domain.append(('id', '!=', self._origin.id))
        if 'website_id' in self._fields and self.website_id:
            domain.append(('website_id', 'in', [False, self.website_id.id]))
        if 'is_published' in self._fields:
            domain.append(('is_published', '=', True))
        return domain

    @api.depends('city_ids', 'company_id')
    def _compute_city_overlap_warning(self):
        for carrier in self:
            carrier.city_overlap_warning = False
            if not carrier.city_ids:
                continue
            others = self.with_context(active_test=True).search(carrier._get_city_overlap_domain())
            lines = []
            for other in others:
                shared = carrier.city_ids & other.city_ids
                if not shared:
                    continue
                names = ', '.join(shared[:10].mapped('name'))
                if len(shared) > 10:
                    names += _(' y %s más', len(shared) - 10)
                lines.append(_('«%(method)s»: %(cities)s', method=other.name, cities=names))
            if lines:
                carrier.city_overlap_warning = _(
                    "Estos municipios también están en otros métodos publicados en el mismo sitio. "
                    "Si el sitio usa «Un solo método por municipio», se ofrecerá el de mayor "
                    "prioridad (menor secuencia); si no, el cliente verá ambos:\n%s",
                    '\n'.join(lines),
                )

    # -------------------------------------------------------------------------
    # Onchanges
    # -------------------------------------------------------------------------

    @api.onchange('state_ids', 'country_ids')
    def _onchange_state_ids_city_ids(self):
        """Quitar los municipios que ya no pertenecen a las provincias/países elegidos."""
        for carrier in self:
            if not carrier.city_ids:
                continue
            if carrier.state_ids:
                carrier.city_ids = carrier.city_ids.filtered(
                    lambda city: city.state_id._origin in carrier.state_ids._origin
                )
            elif carrier.country_ids:
                carrier.city_ids = carrier.city_ids.filtered(
                    lambda city: city.country_id._origin in carrier.country_ids._origin
                )
            else:
                carrier.city_ids = False

    # -------------------------------------------------------------------------
    # Disponibilidad
    # -------------------------------------------------------------------------

    def _match_address(self, partner):
        """Extiende la regla estándar (país, provincia, prefijo postal) con el municipio."""
        if not super()._match_address(partner):
            return False
        if self.city_ids and partner.city_id not in self.city_ids:
            return False
        return True

    # -------------------------------------------------------------------------
    # Acciones
    # -------------------------------------------------------------------------

    def action_open_city_import(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Importar municipios'),
            'res_model': 'delivery.carrier.city.import',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_carrier_id': self.id},
        }
