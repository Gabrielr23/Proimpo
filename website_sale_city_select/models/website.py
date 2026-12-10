from odoo import _, fields, models


class Website(models.Model):
    _inherit = 'website'

    shop_city_select = fields.Boolean(
        string='Seleccionar municipio del maestro',
        help="En el checkout, el cliente elige Departamento y luego Municipio de una lista "
             "(maestro de ciudades). Aplica a los países con «Exigir ciudades».",
    )
    shop_city_select_covered_only = fields.Boolean(
        string='Mostrar solo destinos con cobertura',
        default=True,
        help="En las direcciones de entrega, la lista de departamentos y municipios solo muestra "
             "los que tienen al menos un método de envío publicado en este sitio. Al guardar, "
             "se rechaza un municipio sin cobertura.",
    )
    shop_single_method_per_city = fields.Boolean(
        string='Un solo método por municipio',
        default=True,
        help="Si un municipio está habilitado en varios métodos de envío y todos cumplen sus "
             "reglas de disponibilidad, el checkout ofrece solo el de mayor prioridad (menor "
             "secuencia). Si ese no aplica (p. ej. por peso), se ofrece el siguiente.",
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

    def _shop_get_state_cities(self, state, covered_only=False):
        """Municipios del departamento, para el selector (opcionalmente solo los con cobertura)."""
        cities = self.env['res.city'].sudo().search([('state_id', '=', state.id)], order='name')
        if covered_only:
            covered = self._shop_get_covered_cities()
            if covered is not None:
                cities = cities & covered
        return cities

    # -------------------------------------------------------------------------
    # Cobertura: municipios con al menos un método de envío publicado en el sitio
    # -------------------------------------------------------------------------

    def _shop_get_coverage_carriers(self):
        self.ensure_one()
        Carrier = self.env['delivery.carrier'].sudo().with_context(website_id=self.id)
        return Carrier.search([
            ('website_published', '=', True),
            *Carrier._check_company_domain(self.company_id),
        ])

    def _shop_get_covered_cities(self):
        """Municipios cubiertos por algún método publicado en el sitio.

        - Método con municipios: esos municipios.
        - Método sin municipios pero con provincias (o países): todos los municipios de ellas.
        - Si ningún método restringe por municipio, o alguno no restringe destino en absoluto,
          devuelve None (sin filtro): la cobertura no se puede expresar como lista de municipios.
        """
        self.ensure_one()
        carriers = self._shop_get_coverage_carriers()
        if not carriers or not any(carriers.mapped('city_ids')):
            return None
        City = self.env['res.city'].sudo()
        covered = City
        for carrier in carriers:
            if carrier.city_ids:
                covered |= carrier.city_ids
            elif carrier.state_ids:
                covered |= City.search([('state_id', 'in', carrier.state_ids.ids)])
            elif carrier.country_ids:
                covered |= City.search([('country_id', 'in', carrier.country_ids.ids)])
            else:
                return None
        return covered

    def _is_shop_covered_only_active(self, country):
        """Filtrar departamentos/municipios por cobertura para este país."""
        self.ensure_one()
        return bool(
            self.shop_city_select_covered_only
            and self._is_shop_city_select_active(country)
            and self._shop_get_covered_cities() is not None
        )

    def _shop_validate_city_coverage(self, address_values):
        """(campos inválidos, mensajes) si el municipio de una dirección de entrega no tiene cobertura."""
        self.ensure_one()
        country = self.env['res.country'].sudo().browse(address_values.get('country_id'))
        city = self.env['res.city'].sudo().browse(address_values.get('city_id') or [])
        if not city or not self._is_shop_covered_only_active(country):
            return set(), []
        if city not in self._shop_get_covered_cities():
            return {'city_id'}, [_(
                "Aún no realizamos envíos a %(city)s (%(state)s). Elige un municipio con cobertura.",
                city=city.name, state=city.state_id.name,
            )]
        return set(), []
