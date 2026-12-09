from odoo.http import request, route
from odoo.tools.translate import code_translations

from odoo.addons.website_sale.controllers.main import WebsiteSale


class WebsiteSaleCitySelect(WebsiteSale):

    # -------------------------------------------------------------------------
    # Formulario de dirección
    # -------------------------------------------------------------------------

    def _prepare_address_form_values(self, order_sudo, partner_sudo, address_type, **kwargs):
        values = super()._prepare_address_form_values(
            order_sudo, partner_sudo, address_type=address_type, **kwargs
        )
        website = request.website
        if website._is_shop_country_restricted():
            national = website._get_shop_national_country().sudo()
            if values['country'] != national:
                # Ignora GeoIP y direcciones antiguas de otro país.
                values['state_id'] = False
            values.update({
                'country': national,
                'countries': national,
                'country_states': national.state_ids,
            })
        country = values['country']
        state = request.env['res.country.state'].sudo().browse(values.get('state_id') or [])
        city_select_active = website._is_shop_city_select_active(country)
        selected_city = partner_sudo.city_id if city_select_active else partner_sudo.city_id.browse()
        if selected_city and selected_city.state_id != state:
            selected_city = selected_city.browse()
        values.update({
            'shop_hide_country': website._is_shop_country_restricted(),
            'shop_city_select_enabled': website.shop_city_select,
            'shop_city_select_active': city_select_active,
            'shop_state_cities': website._shop_get_state_cities(state) if state else request.env['res.city'],
            'shop_selected_city': selected_city,
        })
        return values

    def _parse_form_data(self, form_data):
        address_values, extra_form_data = super()._parse_form_data(form_data)
        request.website._shop_prepare_city_address_values(address_values)
        return address_values, extra_form_data

    def _validate_address_values(self, address_values, partner_sudo, address_type, *args, **kwargs):
        invalid_fields, missing_fields, error_messages = super()._validate_address_values(
            address_values, partner_sudo, address_type, *args, **kwargs
        )
        invalid, messages = request.website._shop_validate_city_address_values(address_values)
        invalid_fields |= invalid
        error_messages += messages
        return invalid_fields, missing_fields, error_messages

    def _shop_adjust_mandatory_fields(self, field_names, country_sudo):
        """Campos obligatorios cuando el selector de municipio aplica al país.

        - Se agregan `city_id` y `state_id`.
        - Se quita `zip`: el código postal no se usa para el flete (Colombia lo exige por
          defecto en Odoo).
        - NO se quita `city`: otras localizaciones (p. ej. l10n_co_edi_website_sale) hacen
          `remove('city')` y fallarían si ya no está. No hace falta quitarla porque
          `_parse_form_data` la completa con el nombre del municipio y el JS la marca como
          no obligatoria en el navegador.
        """
        if request.website._is_shop_city_select_active(country_sudo):
            field_names = set(field_names)
            field_names.discard('zip')
            field_names |= {'city_id', 'state_id'}
        return field_names

    def _get_mandatory_billing_address_fields(self, country_sudo):
        field_names = super()._get_mandatory_billing_address_fields(country_sudo)
        return self._shop_adjust_mandatory_fields(field_names, country_sudo)

    def _get_mandatory_delivery_address_fields(self, country_sudo):
        field_names = super()._get_mandatory_delivery_address_fields(country_sudo)
        return self._shop_adjust_mandatory_fields(field_names, country_sudo)

    @route()
    def shop_country_info(self, country, address_type, **kw):
        result = super().shop_country_info(country, address_type, **kw)
        result['shop_city_select'] = request.website._is_shop_city_select_active(country)
        return result

    @route(
        '/shop/city_select/state_cities/<int:state_id>',
        type='json', auth='public', methods=['POST'], website=True, readonly=True,
    )
    def shop_city_select_state_cities(self, state_id, **kw):
        state = request.env['res.country.state'].sudo().browse(state_id).exists()
        if not state:
            return {'cities': []}
        cities = request.website._shop_get_state_cities(state)
        return {'cities': [(city.id, city.name) for city in cities]}

    # -------------------------------------------------------------------------
    # Pago
    # -------------------------------------------------------------------------

    def _get_shop_payment_errors(self, order):
        errors = super()._get_shop_payment_errors(order)
        city = order.partner_shipping_id.city_id
        if city and order._has_deliverable_products() and not order._get_delivery_methods():
            title = request.env._("Aún no realizamos envíos a %(city)s (%(state)s).",
                                  city=city.name, state=city.state_id.name)
            message = request.env._(
                "Puedes usar otra dirección de entrega en un municipio con cobertura."
            )
            # Reemplaza el error genérico de Odoo («No shipping method is available…»).
            source = "Sorry, we are unable to ship your order."
            translated = code_translations.get_python_translations(
                'website_sale', request.env.lang or 'en_US'
            ).get(source, source)
            errors = [error for error in errors if error[0] not in (source, translated)]
            errors.insert(0, (title, message))
        return errors
