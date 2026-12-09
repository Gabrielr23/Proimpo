from odoo import _, fields, models


class Website(models.Model):
    _inherit = 'website'

    shop_city_select = fields.Boolean(
        string='Seleccionar municipio del maestro',
        help="En el checkout, el cliente elige Departamento y luego Municipio de una lista "
             "(maestro de ciudades). Aplica a los países con «Exigir ciudades».",
    )
    shop_allow_international_shipping = fields.Boolean(
        string='Permitir envíos internacionales',
        help="Apagado: el campo País no se muestra y toda dirección queda en el país de la "
             "compañía del sitio. Encendido: el cliente puede elegir otro país.",
    )

    # -------------------------------------------------------------------------
    # Reglas (sin dependencia de la petición HTTP, para poder probarlas)
    # -------------------------------------------------------------------------

    def _get_shop_national_country(self):
        self.ensure_one()
        return self.company_id.country_id

    def _is_shop_country_restricted(self):
        """El sitio solo acepta direcciones en su país nacional."""
        self.ensure_one()
        return not self.shop_allow_international_shipping and bool(self._get_shop_national_country())

    def _is_shop_city_select_active(self, country):
        """El selector de municipio aplica a este país en este sitio."""
        self.ensure_one()
        return bool(self.shop_city_select and country and country.enforce_cities)

    def _shop_prepare_city_address_values(self, address_values):
        """Normaliza los valores de dirección recibidos del formulario (in place).

        - Fuerza el país nacional cuando el sitio no permite envíos internacionales.
        - Con el selector de municipio activo para el país: completa `city` (y la provincia si
          falta) a partir de `city_id`.
        - Con el selector activo pero un país que no exige ciudades: limpia `city_id`.
        """
        self.ensure_one()
        Country = self.env['res.country'].sudo()
        if self._is_shop_country_restricted():
            address_values['country_id'] = self._get_shop_national_country().id
        country = Country.browse(address_values.get('country_id'))
        if not self.shop_city_select:
            return address_values
        if self._is_shop_city_select_active(country):
            city = self.env['res.city'].sudo().browse(address_values.get('city_id') or [])
            if city.exists():
                address_values['city'] = city.name
                if not address_values.get('state_id') and city.state_id:
                    address_values['state_id'] = city.state_id.id
            else:
                address_values['city_id'] = False
        elif 'city_id' in address_values:
            address_values['city_id'] = False
        return address_values

    def _shop_validate_city_address_values(self, address_values):
        """Devuelve (campos inválidos, mensajes) de las reglas de país y municipio."""
        self.ensure_one()
        invalid_fields, messages = set(), []
        national = self._get_shop_national_country()
        if self._is_shop_country_restricted() and address_values.get('country_id') != national.id:
            invalid_fields.add('country_id')
            messages.append(_("Solo realizamos envíos a %s.", national.name))
        country = self.env['res.country'].sudo().browse(address_values.get('country_id'))
        if self._is_shop_city_select_active(country) and address_values.get('city_id'):
            city = self.env['res.city'].sudo().browse(address_values['city_id'])
            state_id = address_values.get('state_id')
            if city.country_id != country or (state_id and city.state_id.id != state_id):
                invalid_fields.add('city_id')
                messages.append(_("El municipio seleccionado no pertenece al departamento elegido."))
        return invalid_fields, messages

    def _shop_get_state_cities(self, state):
        """Municipios del departamento, para el selector."""
        return self.env['res.city'].sudo().search([('state_id', '=', state.id)], order='name')
