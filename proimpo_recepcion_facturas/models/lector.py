"""Lectura de los archivos de factura electrónica de la DIAN (sin acceso a la base de datos)."""
import io
import re
import unicodedata
import zipfile
from datetime import date, timedelta

from lxml import etree

MAX_ARCHIVO = 20 * 1024 * 1024
MAX_ENTRADAS = 40
TIPOS = {'Invoice': 'factura', 'CreditNote': 'nota_credito', 'DebitNote': 'nota_debito', 'ApplicationResponse': 'evento'}


def es_zip(nombre, contenido):
    return (nombre or '').lower().endswith('.zip') and contenido[:2] == b'PK'


def abrir_zip(contenido, nivel=0):
    """Devuelve [(nombre, bytes)] con los XML y PDF del ZIP."""
    salida = []
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            for info in z.infolist()[:MAX_ENTRADAS]:
                nombre = info.filename.replace('\\', '/').rsplit('/', 1)[-1]
                ext = nombre.lower().rsplit('.', 1)[-1]
                if info.is_dir() or info.file_size > MAX_ARCHIVO or ext not in ('xml', 'pdf', 'zip'):
                    continue
                datos = z.read(info)
                if ext == 'zip':
                    if nivel == 0:
                        salida += abrir_zip(datos, 1)
                else:
                    salida.append((nombre, datos))
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError):
        return salida
    return salida


def solo_digitos(texto):
    return re.sub(r'\D', '', texto or '')


def digito_verificacion(nit):
    pesos = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)
    resto = sum(int(d) * p for d, p in zip(reversed(nit), pesos)) % 11
    return str(resto if resto < 2 else 11 - resto)


def nit_coincide(vat, nit):
    """Compara un NIT guardado (con o sin dígito de verificación) con el NIT del XML."""
    a, b = solo_digitos(vat), solo_digitos(nit)
    if not a or not b:
        return False
    # Con guion, lo que sigue es el dígito de verificación: no importa si quedó mal escrito.
    if '-' in (vat or '') and solo_digitos(vat.rsplit('-', 1)[0]) == b:
        return True
    return a == b or a == b + digito_verificacion(b) or b == a + digito_verificacion(a)


def normalizar_numero(numero):
    return re.sub(r'[^A-Z0-9]', '', (numero or '').upper())


def _numero(texto):
    try:
        return float((texto or '0').strip() or 0)
    except ValueError:
        return 0.0


def buscar_oc(campo_oc, textos):
    """Números de OC como P45022. En el campo de la OC se acepta sin la P; en notas debe decir P, OC u orden."""
    hallados = []
    campo = (campo_oc or '').upper()
    hallados += re.findall(r'(?<![A-Z0-9])P?[\s\-#.]*0*(\d{4,6})(?!\d)', campo)
    for texto in textos:
        t = (texto or '').upper()
        hallados += re.findall(r'(?<![A-Z0-9])P[\s\-#.]*0*(\d{5,6})(?!\d)', t)
        hallados += re.findall(
            r'(?<![A-Z])(?:O\.?\s?C\.?|ORDEN(?:\s+DE)?\s+COMPRA|ORDEN|PEDIDO)[\s:#NOº°.\-]{0,8}P?0*(\d{5,6})(?!\d)', t)
    return list(dict.fromkeys('P' + n.zfill(5) for n in hallados))


def leer_xml(contenido):
    """Devuelve un diccionario con los datos del documento, o None si no es un documento de la DIAN."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_comments=True)
    try:
        raiz = etree.fromstring(contenido, parser)
        if etree.QName(raiz).localname == 'AttachedDocument':
            interno = raiz.findtext('./{*}Attachment/{*}ExternalReference/{*}Description')
            if not interno:
                return None
            raiz = etree.fromstring(interno.strip().encode(), parser)
    except (etree.XMLSyntaxError, ValueError):
        return None
    tipo = TIPOS.get(etree.QName(raiz).localname)
    if not tipo:
        return None
    if tipo == 'evento':
        return {'tipo': tipo, 'numero': raiz.findtext('./{*}ID')}

    def nit(rol):
        nodo = raiz.find(f'./{{*}}{rol}/{{*}}Party/{{*}}PartyTaxScheme/{{*}}CompanyID')
        return solo_digitos(nodo.text) if nodo is not None else ''

    total = raiz.find('./{*}LegalMonetaryTotal')
    if total is None:
        total = raiz.find('./{*}RequestedMonetaryTotal')

    def monto(nombre):
        return _numero(total.findtext(f'./{{*}}{nombre}')) if total is not None else 0.0

    iva = otros = 0.0
    for nodo in raiz.findall('./{*}TaxTotal'):
        for sub in nodo.findall('./{*}TaxSubtotal'):
            valor = _numero(sub.findtext('./{*}TaxAmount'))
            if (sub.findtext('./{*}TaxCategory/{*}TaxScheme/{*}ID') or '').strip() == '01':
                iva += valor
            else:
                otros += valor
    notas = [n.text for n in raiz.findall('./{*}Note')]
    notas += [n.text for n in raiz.findall('.//{*}InvoiceLine/{*}Note')]
    notas += [n.text for n in raiz.findall('.//{*}InvoiceLine/{*}Item/{*}Description')]
    campo_oc = (raiz.findtext('./{*}OrderReference/{*}ID') or '').strip()
    return {
        'tipo': tipo,
        'numero': (raiz.findtext('./{*}ID') or '').strip(),
        'cufe': (raiz.findtext('./{*}UUID') or '').strip().lower(),
        'nit_proveedor': nit('AccountingSupplierParty'),
        'nit_cliente': nit('AccountingCustomerParty'),
        'proveedor': (raiz.findtext('./{*}AccountingSupplierParty/{*}Party/{*}PartyTaxScheme/{*}RegistrationName') or '').strip(),
        'moneda': (raiz.findtext('./{*}DocumentCurrencyCode') or 'COP').strip(),
        'base': monto('LineExtensionAmount') - monto('AllowanceTotalAmount') + monto('ChargeTotalAmount'),
        'iva': iva,
        'otros_impuestos': otros,
        'total': monto('PayableAmount'),
        'campo_oc': campo_oc,
        'ordenes': buscar_oc(campo_oc, notas),
        'factura_afectada': (raiz.findtext('./{*}BillingReference/{*}InvoiceDocumentReference/{*}ID') or '').strip(),
    }


def revisar_archivos(archivos, nit_propio):
    """Clasifica [(nombre, bytes)] ya extraídos. Devuelve (accion, datos): 'factura', 'evento', 'propia' o 'sin_xml'."""
    for nombre, contenido in archivos:
        if not nombre.lower().endswith('.xml'):
            continue
        datos = leer_xml(contenido)
        if not datos:
            continue
        if datos['tipo'] == 'evento':
            return 'evento', datos
        if nit_propio and nit_coincide(nit_propio, datos['nit_proveedor']):
            return 'propia', datos
        return 'factura', datos
    return 'sin_xml', None


def festivos_colombia(anio):
    """Festivos de ley: fijos, trasladados al lunes (Ley 51 de 1983) y los que dependen de la Pascua."""
    a, b, c = anio % 19, anio // 100, anio % 100
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    mes, dia = divmod(h + m - 7 * n + 114, 31)
    pascua = date(anio, mes, dia + 1)
    fijos = [date(anio, *f) for f in ((1, 1), (5, 1), (7, 20), (8, 7), (12, 8), (12, 25))]
    al_lunes = [date(anio, *f) for f in ((1, 6), (3, 19), (6, 29), (8, 15), (10, 12), (11, 1), (11, 11))]
    al_lunes = [f + timedelta(days=-f.weekday() % 7) for f in al_lunes]
    moviles = [pascua + timedelta(days=x) for x in (-3, -2, 43, 64, 71)]
    return set(fijos + al_lunes + moviles)


def palabras(texto):
    """Palabras y códigos de un nombre, sin tildes ni mayúsculas, para comparar descripciones."""
    texto = unicodedata.normalize('NFKD', texto or '').encode('ascii', 'ignore').decode().upper()
    return {p for p in re.findall(r'[A-Z0-9]+', texto) if len(p) > 1}


def separar_facturas(archivos):
    """Divide [(nombre, bytes)] en grupos de un solo documento, cada uno con su PDF.

    Un ZIP o un correo puede traer varias facturas; cada PDF va con el XML del mismo nombre y, si no hay
    coincidencia, con el primero.
    """
    xmls = [a for a in archivos if a[0].lower().endswith('.xml') and leer_xml(a[1])]
    if len(xmls) <= 1:
        return [archivos] if archivos else []
    otros = [a for a in archivos if a not in xmls]

    def clave(nombre):
        # ad0901... (XML) y fv0901... (PDF) comparten el número y solo cambian las letras iniciales.
        return re.sub(r'^[a-z]{1,3}(?=\d)', '', nombre.lower().rsplit('.', 1)[0])

    grupos = [[xml] for xml in xmls]
    for archivo in otros:
        destino = next((g for g in grupos if clave(g[0][0]) == clave(archivo[0])), grupos[0])
        destino.append(archivo)
    return grupos


def hacer_zip(archivos):
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, 'w', zipfile.ZIP_DEFLATED) as z:
        for nombre, datos in archivos:
            z.writestr(nombre, datos)
    return salida.getvalue()
