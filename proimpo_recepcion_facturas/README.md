# Recepción de facturas de proveedor

Lee el ZIP o XML de la factura electrónica (carga manual o correo), la cruza con la OC y avisa al responsable. Nunca causa sola.

## Instalar en Test
1. Subir esta carpeta a la rama Test del repositorio de Odoo.sh y esperar la reconstrucción.
2. Aplicaciones → Actualizar lista de aplicaciones → instalar "PROIMPO - Recepción de facturas de proveedor".
3. Ajustes → Usuarios y compañías → Compañías → PROIMPO S.A.S → pestaña "Recepción de facturas":
   activar, dejar la tolerancia en 1.000 y elegir quien causa, quienes reciben en almacén y quien atiende excepciones.

Mientras no se active en una compañía, sus facturas siguen funcionando igual que antes.

## Uso
Contabilidad → Proveedores → Facturas recibidas.

En la OC se avisa cuando el centro de costo no corresponde a la cuenta de gasto (51, 52, 72 y 73). En la pestaña de la compañía se puede cambiar a "No dejar confirmar la OC". No revisa productos inventariables.

## Límites
- La ReteFuente se propone según el contacto (Contabilidad → Compra → ReteFuente compras); si no tiene regla, según la última factura causada del proveedor. Se aplica desde el primer peso, sin bases mínimas. No detecta cambios de régimen: revisarla.
- Si la factura cubre solo una parte de lo recibido, se cruza cuando cada línea tiene el mismo precio y un producto claro en la OC. Si hay duda entre productos, queda "Con diferencia". Si facturan más de lo recibido, pero no más de lo pedido, se avisa al comprador y también al almacén.
- Las notas crédito y las cuentas de cobro se clasifican, pero se registran a mano.
