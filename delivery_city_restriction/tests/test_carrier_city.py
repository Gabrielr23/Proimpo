from odoo.fields import Command
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCarrierCity(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.country = cls.env['res.country'].create({'name': 'Tierra Test', 'code': 'ZT'})
        cls.state_valle, cls.state_ant = cls.env['res.country.state'].create([
            {'name': 'Valle Test', 'code': 'VT', 'country_id': cls.country.id},
            {'name': 'Antioquia Test', 'code': 'AT', 'country_id': cls.country.id},
        ])
        City = cls.env['res.city']
        cls.cali, cls.tulua, cls.buenaventura = City.create([
            {'name': 'Cali T', 'state_id': cls.state_valle.id, 'country_id': cls.country.id},
            {'name': 'Tulua T', 'state_id': cls.state_valle.id, 'country_id': cls.country.id},
            {'name': 'Buenaventura T', 'state_id': cls.state_valle.id, 'country_id': cls.country.id},
        ])
        cls.medellin = City.create({'name': 'Medellin T', 'state_id': cls.state_ant.id, 'country_id': cls.country.id})

        product = cls.env['product.product'].create({'name': 'Envío test', 'type': 'service'})
        Carrier = cls.env['delivery.carrier']
        cls.local = Carrier.create({
            'name': 'Local 10000',
            'product_id': product.id,
            'fixed_price': 10000,
            'country_ids': [Command.set(cls.country.ids)],
            'state_ids': [Command.set(cls.state_valle.ids)],
            'city_ids': [Command.set(cls.cali.ids)],
        })
        cls.national = Carrier.create({
            'name': 'Nacional 15000',
            'product_id': product.id,
            'fixed_price': 15000,
            'country_ids': [Command.set(cls.country.ids)],
            'state_ids': [Command.set((cls.state_valle | cls.state_ant).ids)],
            'city_ids': [Command.set((cls.tulua | cls.medellin).ids)],
        })
        cls.unrestricted = Carrier.create({
            'name': 'Sin municipios',
            'product_id': product.id,
            'country_ids': [Command.set(cls.country.ids)],
            'state_ids': [Command.set(cls.state_valle.ids)],
        })

    def _partner(self, city):
        return self.env['res.partner'].create({
            'name': 'Cliente',
            'country_id': self.country.id,
            'state_id': city.state_id.id if city else self.state_valle.id,
            'city_id': city.id if city else False,
        })

    def test_city_in_local_method(self):
        partner = self._partner(self.cali)
        self.assertTrue(self.local._match_address(partner))
        self.assertFalse(self.national._match_address(partner))

    def test_city_in_national_method(self):
        partner = self._partner(self.tulua)
        self.assertFalse(self.local._match_address(partner))
        self.assertTrue(self.national._match_address(partner))

    def test_city_without_coverage(self):
        partner = self._partner(self.buenaventura)
        self.assertFalse(self.local._match_address(partner))
        self.assertFalse(self.national._match_address(partner))

    def test_partner_without_city_id(self):
        partner = self._partner(False)
        self.assertFalse(self.local._match_address(partner))
        self.assertTrue(self.unrestricted._match_address(partner), "Sin municipios = comportamiento estándar")

    def test_unrestricted_carrier_keeps_standard_behaviour(self):
        self.assertTrue(self.unrestricted._match_address(self._partner(self.buenaventura)))
        self.assertFalse(self.unrestricted._match_address(self._partner(self.medellin)),
                         "La regla estándar de provincia se sigue aplicando")

    def test_overlap_warning(self):
        self.assertFalse(self.local.city_overlap_warning)
        self.national.city_ids = [Command.link(self.cali.id)]
        if 'is_published' in self.national._fields:  # website_sale instalado: solo métodos publicados
            self.national.is_published = True
        self.local.invalidate_recordset(['city_overlap_warning'])
        self.assertIn('Nacional 15000', self.local.city_overlap_warning)
        self.assertIn('Cali T', self.local.city_overlap_warning)

    def test_onchange_removes_cities_of_removed_state(self):
        with Form(self.national) as form:
            form.state_ids.remove(self.state_ant.id)
        self.assertEqual(self.national.city_ids, self.tulua)
