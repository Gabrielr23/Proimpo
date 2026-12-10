import base64
import csv
import io
import re
import unicodedata

from odoo import _, api, fields, models
from odoo.exceptions import UserError

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None

PROVINCE_HEADERS = {'PROVINCIA ODOO', 'PROVINCIA', 'DEPARTAMENTO', 'DEPTO', 'STATE', 'ESTADO', 'STATE_ID'}
CITY_HEADERS = {'CIUDAD ODOO', 'CIUDAD', 'MUNICIPIO', 'CITY', 'CITY_ID/NAME', 'NOMBRE'}
ID_HEADERS = {'ID', 'CITY_ID', 'ID CIUDAD', 'ID EXTERNO', 'EXTERNAL ID', 'CITY_ID/ID', 'CITY_ID/.ID', '.ID'}
ZONE_HEADERS = {'ZONA', 'ZONE'}

# Nombres frecuentes que no coinciden con el maestro (normalizados).
CITY_ALIASES = {
    'CARTAGENA': ['CARTAGENA DE INDIAS'],
    'BUGA': ['GUADALAJARA DE BUGA'],
    'BOGOTA': ['BOGOTA D.C.', 'BOGOTA, D.C.', 'BOGOTA DC'],
    'RETIRO': ['EL RETIRO'],
}


def normalize(value):
    """Mayúsculas, sin tildes, sin sufijo de país '(CO)' y con espacios simples."""
    if value is None:
        return ''
    value = str(value).strip()
    value = unicodedata.normalize('NFKD', value)
    value = ''.join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r'\s*\([A-Za-z]{2}\)\s*$', '', value)
    value = re.sub(r'\s+', ' ', value)
    return value.upper().strip()


class DeliveryCarrierCityImport(models.TransientModel):
    _name = 'delivery.carrier.city.import'
    _description = 'Importar municipios a un método de envío'

    carrier_id = fields.Many2one('delivery.carrier', string='Método de envío', required=True, ondelete='cascade')
    file = fields.Binary(string='Archivo (.xlsx o .csv)', required=True)
    filename = fields.Char()
    sheet_name = fields.Char(
        string='Hoja',
        help="Nombre de la hoja de Excel a leer (p. ej. 10000 o 15000). "
             "Vacío: la primera hoja que tenga columnas de provincia y ciudad.",
    )
    exclude_zone_z = fields.Boolean(
        string='Excluir zona Z',
        default=True,
        help="Omite las filas cuya columna «Zona» sea Z (pendientes de aprobación).",
    )
    mode = fields.Selection(
        [('add', 'Agregar a los municipios actuales'), ('replace', 'Reemplazar los municipios actuales')],
        string='Modo', default='add', required=True,
    )
    state = fields.Selection([('upload', 'Cargar'), ('preview', 'Vista previa')], default='upload')
    line_ids = fields.One2many('delivery.carrier.city.import.line', 'wizard_id', string='Resultado')
    found_count = fields.Integer(compute='_compute_counts')
    issue_count = fields.Integer(compute='_compute_counts')
    skipped_count = fields.Integer(compute='_compute_counts')

    @api.depends('line_ids.status')
    def _compute_counts(self):
        for wizard in self:
            statuses = wizard.line_ids.mapped('status')
            wizard.found_count = statuses.count('found')
            wizard.skipped_count = statuses.count('skipped')
            wizard.issue_count = len(statuses) - wizard.found_count - wizard.skipped_count

    # -------------------------------------------------------------------------
    # Lectura del archivo
    # -------------------------------------------------------------------------

    def _read_rows(self):
        """Devuelve una lista de diccionarios {encabezado normalizado: valor}."""
        self.ensure_one()
        content = base64.b64decode(self.file)
        name = (self.filename or '').lower()
        if name.endswith('.csv'):
            return self._read_csv(content)
        return self._read_xlsx(content)

    def _read_csv(self, content):
        text = content.decode('utf-8-sig', errors='replace')
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t')
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(io.StringIO(text), dialect)
        rows = list(reader)
        return self._rows_to_dicts(rows)

    def _read_xlsx(self, content):
        if openpyxl is None:
            raise UserError(_("La librería openpyxl no está instalada en el servidor. Use un archivo CSV."))
        try:
            workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as error:
            raise UserError(_("No se pudo leer el archivo de Excel: %s", error)) from error
        if self.sheet_name:
            sheet_names = [s for s in workbook.sheetnames if s.strip().lower() == self.sheet_name.strip().lower()]
            if not sheet_names:
                raise UserError(_(
                    "La hoja «%(sheet)s» no existe. Hojas disponibles: %(sheets)s",
                    sheet=self.sheet_name, sheets=', '.join(workbook.sheetnames),
                ))
        else:
            sheet_names = workbook.sheetnames
        for sheet_name in sheet_names:
            rows = [list(row) for row in workbook[sheet_name].iter_rows(values_only=True)]
            dicts = self._rows_to_dicts(rows)
            if dicts is not None:
                return dicts
        raise UserError(_(
            "No se encontraron columnas de provincia y ciudad (o ID) en el archivo. "
            "Encabezados esperados, por ejemplo: «Provincia Odoo» y «Ciudad Odoo»."
        ))

    def _rows_to_dicts(self, rows):
        """Busca la fila de encabezados en las primeras 10 filas y convierte el resto."""
        for index, row in enumerate(rows[:10]):
            headers = [normalize(cell) for cell in row]
            has_city = any(h in CITY_HEADERS for h in headers)
            has_id = any(h in ID_HEADERS for h in headers)
            if has_city or has_id:
                result = []
                for data_row in rows[index + 1:]:
                    if not any(cell not in (None, '') for cell in data_row):
                        continue
                    result.append({
                        headers[i]: data_row[i] for i in range(min(len(headers), len(data_row))) if headers[i]
                    })
                return result
        return None

    @staticmethod
    def _pick(row, header_set):
        for key, value in row.items():
            if key in header_set and value not in (None, ''):
                return value
        return None

    # -------------------------------------------------------------------------
    # Cruce con el maestro
    # -------------------------------------------------------------------------

    def _get_target_countries(self):
        countries = self.carrier_id.country_ids
        if not countries:
            countries = self.env.company.country_id
        return countries

    def _match_rows(self, rows):
        self.ensure_one()
        City = self.env['res.city']
        countries = self._get_target_countries()
        states = self.env['res.country.state'].search([('country_id', 'in', countries.ids)] if countries else [])
        states_by_name = {}
        for state in states:
            states_by_name.setdefault(normalize(state.name), state)
            states_by_name.setdefault(normalize(state.code), state)

        # Índices por (provincia, nombre) y por nombre, en el idioma del usuario y en inglés
        # (el nombre del municipio es traducible).
        cities = City.search([('country_id', 'in', countries.ids)] if countries else [])
        cities_by_key = {}
        cities_by_name = {}
        for lang in {self.env.lang or 'en_US', 'en_US'}:
            for city in cities.with_context(lang=lang):
                name = normalize(city.name)
                key = (city.state_id.id, name)
                cities_by_key[key] = cities_by_key.get(key, City) | city
                cities_by_name[name] = cities_by_name.get(name, City) | city

        lines = []
        for row in rows:
            province = self._pick(row, PROVINCE_HEADERS)
            city_name = self._pick(row, CITY_HEADERS)
            city_ref = self._pick(row, ID_HEADERS)
            zone = self._pick(row, ZONE_HEADERS)
            values = {
                'province_name': province and str(province),
                'city_name': city_name and str(city_name),
                'zone': zone and str(zone),
            }
            if self.exclude_zone_z and normalize(zone) == 'Z':
                values.update(status='skipped', message=_("Zona Z: pendiente de aprobación."))
                lines.append(values)
                continue

            # 1. Por ID (numérico o ID externo).
            if city_ref not in (None, ''):
                city = self._find_city_by_ref(city_ref)
                if city:
                    values.update(status='found', city_id=city.id)
                else:
                    values.update(status='not_found', message=_("ID «%s» no encontrado en el maestro.", city_ref))
                lines.append(values)
                continue

            # 2. Por provincia + nombre.
            state = states_by_name.get(normalize(province)) if province else False
            if province and not state:
                values.update(status='not_found', message=_("Provincia «%s» no encontrada.", province))
                lines.append(values)
                continue
            candidates = self._find_city_candidates(state, normalize(city_name), cities_by_key, cities_by_name)
            if len(candidates) == 1:
                values.update(status='found', city_id=candidates.id)
            elif not candidates:
                values.update(status='not_found', message=_("Municipio no encontrado en la provincia."))
            else:
                values.update(
                    status='ambiguous',
                    message=_("Hay %(n)s registros con ese nombre (IDs: %(ids)s). Elija uno a mano.",
                              n=len(candidates), ids=', '.join(map(str, candidates.ids))),
                )
            lines.append(values)
        return lines

    def _find_city_by_ref(self, ref):
        City = self.env['res.city']
        ref = str(ref).strip()
        if re.fullmatch(r'\d+(\.0)?', ref):
            return City.browse(int(float(ref))).exists()
        record = self.env.ref(ref, raise_if_not_found=False)
        return record if record and record._name == 'res.city' else City

    def _find_city_candidates(self, state, name, cities_by_key, cities_by_name):
        City = self.env['res.city']
        names = [name] + CITY_ALIASES.get(name, [])
        for candidate_name in names:
            if state:
                found = cities_by_key.get((state.id, candidate_name))
            else:
                found = cities_by_name.get(candidate_name)
            if found:
                return found
        return City

    # -------------------------------------------------------------------------
    # Acciones
    # -------------------------------------------------------------------------

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'name': _('Importar municipios'),
        }

    def action_preview(self):
        self.ensure_one()
        rows = self._read_rows()
        if not rows:
            raise UserError(_("El archivo no tiene filas de datos."))
        lines = self._match_rows(rows)
        self.line_ids = [fields.Command.clear()] + [fields.Command.create(vals) for vals in lines]
        self.state = 'preview'
        return self._reopen()

    def action_back(self):
        self.ensure_one()
        self.line_ids = [fields.Command.clear()]
        self.state = 'upload'
        return self._reopen()

    def action_apply(self):
        self.ensure_one()
        cities = self.line_ids.filtered(lambda line: line.status == 'found').city_id
        if not cities:
            raise UserError(_("No hay municipios encontrados para aplicar."))
        carrier = self.carrier_id
        values = {
            'country_ids': [fields.Command.link(c.id) for c in cities.country_id],
            'state_ids': [fields.Command.link(s.id) for s in cities.state_id],
        }
        if self.mode == 'replace':
            values['city_ids'] = [fields.Command.set(cities.ids)]
        else:
            values['city_ids'] = [fields.Command.link(c.id) for c in cities]
        carrier.write(values)
        return {'type': 'ir.actions.act_window_close'}


class DeliveryCarrierCityImportLine(models.TransientModel):
    _name = 'delivery.carrier.city.import.line'
    _description = 'Línea de importación de municipios'
    _order = 'status_sequence, id'

    wizard_id = fields.Many2one('delivery.carrier.city.import', required=True, ondelete='cascade')
    province_name = fields.Char(string='Provincia (archivo)')
    city_name = fields.Char(string='Ciudad (archivo)')
    zone = fields.Char(string='Zona')
    city_id = fields.Many2one('res.city', string='Municipio en Odoo')
    status = fields.Selection([
        ('found', 'Encontrado'),
        ('ambiguous', 'Ambiguo'),
        ('not_found', 'No encontrado'),
        ('skipped', 'Omitido'),
    ], string='Estado', required=True)
    status_sequence = fields.Integer(compute='_compute_status_sequence', store=True)
    message = fields.Char(string='Observación')

    @api.depends('status')
    def _compute_status_sequence(self):
        order = {'not_found': 1, 'ambiguous': 2, 'skipped': 3, 'found': 4}
        for line in self:
            line.status_sequence = order.get(line.status, 9)
