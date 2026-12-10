import base64
import io

from odoo.fields import Command
from odoo.tests import TransactionCase, tagged

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None


@tagged('post_install', '-at_install')
class TestCityImport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.country = cls.env['res.country'].create({'name': 'Tierra Import', 'code': 'ZI'})
        cls.valle, cls.ant = cls.env['res.country.state'].create([
            {'name': 'Valle del Cauca', 'code': 'VCI', 'country_id': cls.country.id},
            {'name': 'Antioquia', 'code': 'ANI', 'country_id': cls.country.id},
        ])
        City = cls.env['res.city']
        cls.cali, cls.jamundi_1, cls.jamundi_2, cls.rionegro, cls.buga = City.create([
            {'name': 'CALI', 'state_id': cls.valle.id, 'country_id': cls.country.id},
            {'name': 'JAMUNDÍ', 'state_id': cls.valle.id, 'country_id': cls.country.id},
            {'name': 'JAMUNDÍ', 'state_id': cls.valle.id, 'country_id': cls.country.id},
            {'name': 'RIONEGRO', 'state_id': cls.ant.id, 'country_id': cls.country.id},
            {'name': 'GUADALAJARA DE BUGA', 'state_id': cls.valle.id, 'country_id': cls.country.id},
        ])
        product = cls.env['product.product'].create({'name': 'Envío', 'type': 'service'})
        cls.carrier = cls.env['delivery.carrier'].create({
            'name': 'Nacional',
            'product_id': product.id,
            'country_ids': [Command.set(cls.country.ids)],
        })

    def _wizard(self, content, filename, **values):
        return self.env['delivery.carrier.city.import'].create({
            'carrier_id': self.carrier.id,
            'file': base64.b64encode(content),
            'filename': filename,
            **values,
        })

    def test_csv_import(self):
        csv_content = (
            "Provincia Odoo;Ciudad Odoo;Zona\n"
            "Valle del Cauca (ZI);Cali;L\n"
            "Valle del Cauca (ZI);JAMUNDÍ;L\n"
            "Antioquia (ZI);Rionegro;N\n"
            "Valle del Cauca (ZI);Buga;N\n"
            "Valle del Cauca (ZI);Buenaventura;N\n"
            "Antioquia (ZI);Medellín;Z\n"
        ).encode()
        wizard = self._wizard(csv_content, 'cobertura.csv')
        wizard.action_preview()
        by_city = {line.city_name: line for line in wizard.line_ids}
        self.assertEqual(by_city['Cali'].status, 'found')
        self.assertEqual(by_city['Cali'].city_id, self.cali)
        self.assertEqual(by_city['JAMUNDÍ'].status, 'ambiguous')
        self.assertEqual(by_city['Rionegro'].city_id, self.rionegro)
        self.assertEqual(by_city['Buga'].city_id, self.buga, "Alias Buga → Guadalajara de Buga")
        self.assertEqual(by_city['Buenaventura'].status, 'not_found')
        self.assertEqual(by_city['Medellín'].status, 'skipped')

        wizard.action_apply()
        self.assertEqual(self.carrier.city_ids, self.cali | self.rionegro | self.buga)
        self.assertEqual(self.carrier.state_ids, self.valle | self.ant)

    def test_xlsx_import_with_sheet(self):
        if openpyxl is None:
            self.skipTest("openpyxl no disponible")
        workbook = openpyxl.Workbook()
        workbook.active.title = 'Instrucciones'
        workbook.active.append(['Texto libre'])
        sheet = workbook.create_sheet('10000')
        sheet.append(['Provincia Odoo', 'Ciudad Odoo', 'Zona'])
        sheet.append(['Valle del Cauca (ZI)', 'CALI', 'L'])
        buffer = io.BytesIO()
        workbook.save(buffer)
        wizard = self._wizard(buffer.getvalue(), 'cobertura.xlsx', sheet_name='10000', mode='replace')
        wizard.action_preview()
        self.assertEqual(wizard.found_count, 1)
        wizard.action_apply()
        self.assertEqual(self.carrier.city_ids, self.cali)

    def test_import_by_id(self):
        csv_content = f"ID\n{self.rionegro.id}\n999999999\n".encode()
        wizard = self._wizard(csv_content, 'ids.csv')
        wizard.action_preview()
        self.assertEqual(wizard.found_count, 1)
        self.assertEqual(wizard.issue_count, 1)
