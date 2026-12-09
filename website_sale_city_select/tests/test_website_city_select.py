from odoo.fields import Command
from odoo.tests import HttpCase, TransactionCase, tagged


class CitySelectCommon(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.colombia = cls.env['res.country'].create({
            'name': 'Colombia Test', 'code': 'ZC', 'enforce_cities': True,
        })
        cls.other_country = cls.env['res.country'].create({'name': 'Otro Test', 'code': 'ZO'})
        cls.valle, cls.ant = cls.env['res.country.state'].create([
            {'name': 'Valle Test', 'code': 'VLT', 'country_id': cls.colombia.id},
            {'name': 'Antioquia Test', 'code': 'ANT', 'country_id': cls.colombia.id},
        ])
        City = cls.env['res.city']
        cls.cali, cls.tulua, cls.buenaventura = City.create([
            {'name': 'Cali T', 'state_id': cls.valle.id, 'country_id': cls.colombia.id},
            {'name': 'Tulua T', 'state_id': cls.valle.id, 'country_id': cls.colombia.id},
            {'name': 'Buenaventura T', 'state_id': cls.valle.id, 'country_id': cls.colombia.id},
        ])
        cls.medellin = City.create({'name': 'Medellin T', 'state_id': cls.ant.id, 'country_id': cls.colombia.id})

        cls.website = cls.env['website'].create({'name': 'Tienda Test', 'company_id': cls.env.company.id})
        cls.env.company.country_id = cls.colombia
        cls.website.write({'shop_city_select': True, 'shop_allow_international_shipping': False})


@tagged('post_install', '-at_install')
class TestWebsiteCitySelect(CitySelectCommon):

    def test_defaults_off_on_other_websites(self):
        other = self.env['website'].create({'name': 'Otra tienda'})
        self.assertFalse(other.shop_city_select)
        self.assertFalse(other.shop_allow_international_shipping)
        self.assertFalse(other._is_shop_city_select_active(self.colombia))

    def test_country_forced_when_international_disabled(self):
        values = {'country_id': self.other_country.id, 'state_id': False, 'city_id': False}
        self.website._shop_prepare_city_address_values(values)
        self.assertEqual(values['country_id'], self.colombia.id)

    def test_country_kept_when_international_enabled(self):
        self.website.shop_allow_international_shipping = True
        values = {'country_id': self.other_country.id, 'city_id': self.cali.id, 'city': 'Londres'}
        self.website._shop_prepare_city_address_values(values)
        self.assertEqual(values['country_id'], self.other_country.id)
        self.assertFalse(values['city_id'], "Un país sin «Exigir ciudades» no usa city_id")
        self.assertEqual(values['city'], 'Londres')

    def test_city_name_filled_from_city_id(self):
        values = {'country_id': self.colombia.id, 'state_id': self.valle.id, 'city_id': self.tulua.id, 'city': ''}
        self.website._shop_prepare_city_address_values(values)
        self.assertEqual(values['city'], 'Tulua T')

    def test_city_must_belong_to_state(self):
        values = {'country_id': self.colombia.id, 'state_id': self.ant.id, 'city_id': self.cali.id}
        invalid, messages = self.website._shop_validate_city_address_values(values)
        self.assertIn('city_id', invalid)
        self.assertTrue(messages)

    def test_valid_city(self):
        values = {'country_id': self.colombia.id, 'state_id': self.valle.id, 'city_id': self.cali.id}
        invalid, messages = self.website._shop_validate_city_address_values(values)
        self.assertFalse(invalid)
        self.assertFalse(messages)

    def test_state_cities(self):
        self.assertEqual(
            self.website._shop_get_state_cities(self.valle),
            self.buenaventura | self.cali | self.tulua,
        )


@tagged('post_install', '-at_install')
class TestWebsiteCitySelectHttp(HttpCase):

    def test_state_cities_route(self):
        country = self.env['res.country'].create({'name': 'Colombia Http', 'code': 'ZH', 'enforce_cities': True})
        state = self.env['res.country.state'].create({'name': 'Valle Http', 'code': 'VH', 'country_id': country.id})
        city = self.env['res.city'].create({'name': 'Cali Http', 'state_id': state.id, 'country_id': country.id})
        response = self.make_jsonrpc_request(f'/shop/city_select/state_cities/{state.id}', {})
        self.assertEqual(response['cities'], [[city.id, 'Cali Http']])

    def test_address_page_renders(self):
        website = self.env['website'].get_current_website()
        website.shop_city_select = True
        product = self.env['product.product'].create({
            'name': 'Producto test', 'type': 'consu', 'list_price': 100, 'is_published': True,
            'website_published': True, 'sale_ok': True,
        })
        self.authenticate('admin', 'admin')
        self.make_jsonrpc_request('/shop/cart/update_json', {'product_id': product.id, 'add_qty': 1})
        response = self.url_open('/shop/address')
        self.assertEqual(response.status_code, 200)
        self.assertIn('o_shop_city_select', response.text)
        self.assertIn('data-shop-city-select="1"', response.text)


@tagged('post_install', '-at_install')
class TestPaymentErrors(CitySelectCommon):

    def test_no_coverage_order_has_no_delivery_methods(self):
        product = self.env['product.product'].create({'name': 'Envío', 'type': 'service'})
        self.env['delivery.carrier'].create({
            'name': 'Local',
            'product_id': product.id,
            'is_published': True,
            'website_id': self.website.id,
            'country_ids': [Command.set(self.colombia.ids)],
            'state_ids': [Command.set(self.valle.ids)],
            'city_ids': [Command.set(self.cali.ids)],
        })
        goods = self.env['product.product'].create({'name': 'Cerveza', 'type': 'consu', 'list_price': 50})
        partner = self.env['res.partner'].create({
            'name': 'Cliente', 'country_id': self.colombia.id,
            'state_id': self.valle.id, 'city_id': self.buenaventura.id,
        })
        order = self.env['sale.order'].create({
            'partner_id': partner.id,
            'website_id': self.website.id,
            'order_line': [Command.create({'product_id': goods.id})],
        })
        self.assertFalse(order._get_delivery_methods().filtered(lambda c: c.name == 'Local'))
        partner.city_id = self.cali
        self.assertTrue(order._get_delivery_methods().filtered(lambda c: c.name == 'Local'))


@tagged('post_install', '-at_install')
class TestCitySelectTour(HttpCase):

    def test_address_form_tour(self):
        country = self.env['res.country'].create({'name': 'Colombia Tour', 'code': 'ZR', 'enforce_cities': True})
        valle, ant = self.env['res.country.state'].create([
            {'name': 'Valle Tour', 'code': 'VTR', 'country_id': country.id},
            {'name': 'Antioquia Tour', 'code': 'ATR', 'country_id': country.id},
        ])
        self.env['res.city'].create([
            {'name': 'Cali Tour', 'state_id': valle.id, 'country_id': country.id},
            {'name': 'Tulua Tour', 'state_id': valle.id, 'country_id': country.id},
            {'name': 'Medellin Tour', 'state_id': ant.id, 'country_id': country.id},
        ])
        website = self.env['website'].get_current_website()
        website.company_id.country_id = country
        website.write({'shop_city_select': True, 'shop_allow_international_shipping': False})

        portal = self.env['res.users'].create({
            'name': 'Portal Tour', 'login': 'portal_tour', 'password': 'portal_tour',
            'email': 'portal_tour@example.com',
            'groups_id': [Command.set(self.env.ref('base.group_portal').ids)],
        })
        product = self.env['product.product'].create({
            'name': 'Producto tour', 'type': 'consu', 'list_price': 100,
            'website_published': True, 'sale_ok': True,
        })
        self.env['sale.order'].create({
            'partner_id': portal.partner_id.id,
            'website_id': website.id,
            'order_line': [Command.create({'product_id': product.id})],
        })
        self.start_tour('/shop/address', 'website_sale_city_select_address', login='portal_tour')

        partners = self.env['res.partner'].search([('id', 'child_of', portal.partner_id.id)])
        partner = partners.filtered(lambda p: p.city_id).sorted('id')[-1:]
        self.assertTrue(partner, "Se guardó una dirección con municipio del maestro")
        self.assertEqual(partner.city_id.name, 'Tulua Tour')
        self.assertEqual(partner.city, 'Tulua Tour')
        self.assertEqual(partner.state_id, valle)
        self.assertEqual(partner.country_id, country)
        self.assertFalse(partner.zip, "El código postal no es obligatorio")

    def test_address_form_international_tour(self):
        country = self.env['res.country'].create({'name': 'Colombia Tour', 'code': 'ZR', 'enforce_cities': True})
        self.env['res.country'].create({'name': 'Otro Tour', 'code': 'ZQ', 'enforce_cities': False})
        valle = self.env['res.country.state'].create({'name': 'Valle Tour', 'code': 'VTR', 'country_id': country.id})
        self.env['res.city'].create({'name': 'Cali Tour', 'state_id': valle.id, 'country_id': country.id})
        website = self.env['website'].get_current_website()
        website.company_id.country_id = country
        website.write({'shop_city_select': True, 'shop_allow_international_shipping': True})
        portal = self.env['res.users'].create({
            'name': 'Portal Intl', 'login': 'portal_intl', 'password': 'portal_intl',
            'email': 'portal_intl@example.com',
            'groups_id': [Command.set(self.env.ref('base.group_portal').ids)],
        })
        product = self.env['product.product'].create({
            'name': 'Producto intl', 'type': 'consu', 'list_price': 100,
            'website_published': True, 'sale_ok': True,
        })
        self.env['sale.order'].create({
            'partner_id': portal.partner_id.id,
            'website_id': website.id,
            'order_line': [Command.create({'product_id': product.id})],
        })
        self.start_tour('/shop/address', 'website_sale_city_select_international', login='portal_intl')


@tagged('post_install', '-at_install')
class TestMandatoryFields(HttpCase):

    def test_city_kept_for_other_localizations(self):
        """Otras localizaciones (l10n_co_edi_website_sale) hacen remove('city') sobre el resultado:
        el módulo no debe quitar 'city' antes que ellas."""
        from odoo.addons.website.tools import MockRequest
        from odoo.addons.website_sale_city_select.controllers.main import WebsiteSaleCitySelect
        country = self.env['res.country'].create({'name': 'Colombia M', 'code': 'QM', 'enforce_cities': True})
        website = self.env['website'].get_current_website()
        website.shop_city_select = True
        with MockRequest(self.env, website=website):
            controller = WebsiteSaleCitySelect()
            for method in ('_get_mandatory_address_fields',
                           '_get_mandatory_billing_address_fields',
                           '_get_mandatory_delivery_address_fields'):
                fields = getattr(controller, method)(country)
                self.assertIn('city', fields, method)
            delivery = controller._get_mandatory_delivery_address_fields(country)
            self.assertIn('city_id', delivery)
            self.assertIn('state_id', delivery)
            self.assertNotIn('zip', delivery)
