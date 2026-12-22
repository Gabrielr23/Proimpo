# Recepción de facturas de proveedor

Lee el ZIP o XML de la factura electrónica (carga manual o correo), la cruza con la OC y avisa al responsable. Nunca causa sola.

## Instalar en Test
1. Subir esta carpeta a la rama Test del repositorio de Odoo.sh y esperar la reconstrucción.
2. Aplicaciones → Actualizar lista de aplicaciones → instalar "PROIMPO - Recepción de facturas de proveedor".
3. Ajustes → Usuarios y compañías → Compañías → PROIMPO S.A.S → pestaña "Recepción de facturas":
   activar, dejar la tolerancia en 1.000 y elegir quien causa y quien atiende excepciones.

Mientras no se active en una compañía, sus facturas siguen funcionando igual que antes.

## Uso
Contabilidad → Proveedores → Facturas recibidas.

## Límites
- La retención se propone según la última factura causada del proveedor. No valida bases mínimas ni cambios de régimen: revisarla.
- Si una OC tiene varias entregas pendientes y la factura es solo de una, queda "Con diferencia".
- Las notas crédito y las cuentas de cobro se clasifican, pero se registran a mano.
