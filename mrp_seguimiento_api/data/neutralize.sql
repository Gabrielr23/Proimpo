-- Una copia de producción en test no conserva el token de producción.
UPDATE ir_config_parameter
   SET value = 'DESACTIVADA'
 WHERE key = 'mrp_seguimiento_api.token';
