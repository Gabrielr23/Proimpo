# PROIMPO – Documento soporte sin ReteICA en el XML (Odoo 18, Carvajal)

## Qué hace
- La ReteICA se sigue registrando en el documento soporte: el asiento queda con gasto, ReteICA (2368) y cuenta por pagar neta.
- Al generar el XML que va a Carvajal, retira los subtotales de ReteICA (código DIAN `07`) del grupo de retenciones del encabezado y de las líneas. Si en un grupo quedan otras retenciones, recalcula su total.
- Solo actúa en compras de Colombia (documento soporte y sus notas de ajuste). Las facturas y notas de venta no cambian.
- ReteFuente (06) y ReteIVA (05) se envían como hoy.

## Paso 0 – Confirmar el punto de enganche (2 minutos)
En el Shell de Odoo.sh (rama de pruebas):

    grep -rn "def _l10n_co_edi_generate_xml" ~/src/enterprise/l10n_co_edi/

Debe aparecer una línea en `models/account_move.py`. Si no aparece (o el nombre es otro), **no instalar**: compartir el resultado para ajustar el módulo.

## Instalación (primero en la rama de pruebas)
1. Copiar la carpeta `proimpo_co_ds_sin_reteica` en la raíz del repositorio de Odoo.sh (junto a los demás módulos propios), hacer commit y push a la rama de **staging**.
2. En la base de staging: Aplicaciones → Actualizar lista de aplicaciones → buscar "Documento soporte sin ReteICA" → Instalar.

## Prueba sin enviar nada a Carvajal
En staging, tomar un documento soporte que tenga ReteICA (puede ser uno en borrador o una copia) y, desde el Shell de Odoo.sh:

    odoo-bin shell
    >>> move = env['account.move'].browse(ID_DEL_DOCUMENTO)
    >>> xml = move._l10n_co_edi_generate_xml()
    >>> xml = xml.decode() if isinstance(xml, bytes) else str(xml)
    >>> '<cbc:ID>07</cbc:ID>' in xml        # debe dar False
    >>> '<cbc:ID>06</cbc:ID>' in xml        # True si tiene ReteFuente

Revisar también que el asiento del documento siga mostrando la línea de ReteICA y la cuenta por pagar neta.

**Importante:** en staging no enviar documentos a Carvajal salvo que la compañía esté en "Ambiente de pruebas" de Carvajal; si no, saldrían a producción.

## Paso a producción
1. Merge de staging a producción y actualizar la lista de aplicaciones → Instalar.
2. Primer documento soporte real con ReteICA: confirmar que Carvajal lo acepta y que en el registro (log) del servidor aparece
   `PROIMPO ReteICA: N subtotal(es) de ReteICA retirados del XML de ...`.
3. Desde ese momento ya no se hace la nota aparte de ReteICA.

## Documentos ya rechazados
Para los que hoy están rechazados por ReteICA: con el módulo instalado, devolver a borrador, poner la ReteICA en la línea, confirmar y "Volver a intentar" el envío (sin cancelar, para conservar el número). Reversar la nota manual de ReteICA que se hizo para ese documento, si la hay, para no duplicar la retención.

## Si luego se quiere para DIAN gratuita (RECP)
`l10n_co_dian` arma y firma su propio XML; habría que extender este módulo con el enganche de ese proveedor (antes de la firma). Es un ajuste aparte.
