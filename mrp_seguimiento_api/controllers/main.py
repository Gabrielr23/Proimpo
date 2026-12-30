# -*- coding: utf-8 -*-
import json
import logging

import psycopg2

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request
from odoo.tools import consteq

from ..models.mrp_seguimiento_api import ApiError

_logger = logging.getLogger(__name__)

LARGO_MINIMO_TOKEN = 32


class SeguimientoTiempoApi(http.Controller):

    # type='http' (no 'json'): así el cuerpo es JSON simple, sin la
    # envoltura JSON-RPC de Odoo, y se responden códigos HTTP reales.
    @http.route('/api/v1/seguimiento-tiempo', type='http', auth='none',
                methods=['POST'], csrf=False, save_session=False,
                readonly=False)
    def cargar(self, **_kwargs):
        try:
            env = self._autenticar()
            datos = self._leer_json()
            # Todo o nada: si algo falla se deshace lo ya escrito.
            with env.cr.savepoint():
                respuesta = env['mrp.seguimiento.api']._cargar(datos)
            _logger.info("API seguimiento: hoja %s %s, %s líneas",
                         respuesta['hoja']['numero'], respuesta['hoja']['estado'],
                         len(respuesta['lineas']))
            return request.make_json_response(respuesta, status=201)
        except ApiError as error:
            return self._error(error.status, error.codigo, error.mensaje, error.linea,
                               error.detalle)
        except UserError as error:
            # Reglas propias de Odoo (permisos, compañía, centro de trabajo...).
            return self._error(422, 'ODOO_RECHAZA', str(error))
        except psycopg2.Error:
            # Choque entre dos peticiones simultáneas: Odoo reintenta solo.
            raise
        except Exception:
            _logger.exception("API seguimiento: error inesperado")
            return self._error(500, 'ERROR_INTERNO',
                               "Error inesperado. No se guardó nada. Revisar el log de Odoo.")

    def _error(self, status, codigo, mensaje, linea=None, detalle=None):
        error = {'codigo': codigo, 'mensaje': mensaje}
        if linea:
            error['linea'] = linea
        if detalle:
            error['detalle'] = detalle
        return request.make_json_response({'ok': False, 'error': error}, status=status)

    def _autenticar(self):
        """Valida el token y devuelve el entorno del usuario de la API."""
        Parametros = request.env['ir.config_parameter'].sudo()
        token = (Parametros.get_param('mrp_seguimiento_api.token') or '').strip()
        if len(token) < LARGO_MINIMO_TOKEN:
            raise ApiError(503, 'API_APAGADA',
                           "La API está apagada: el token no está configurado o tiene "
                           "menos de %s caracteres." % LARGO_MINIMO_TOKEN)
        esquema, _sep, recibido = request.httprequest.headers.get(
            'Authorization', '').partition(' ')
        if esquema.lower() != 'bearer' or not consteq(
                recibido.strip().encode(), token.encode()):
            raise ApiError(401, 'TOKEN_INVALIDO', "Token ausente o incorrecto.")

        login = (Parametros.get_param('mrp_seguimiento_api.usuario') or '').strip()
        usuario = request.env['res.users'].sudo().search([('login', '=', login)], limit=1)
        if not usuario or not usuario._is_internal():
            raise ApiError(503, 'USUARIO_NO_CONFIGURADO',
                           "El parámetro mrp_seguimiento_api.usuario no es el login de un "
                           "usuario interno activo.")
        contexto = dict(usuario.with_user(usuario).context_get(),
                        allowed_company_ids=usuario.company_ids.ids)
        request.update_env(user=usuario.id, context=contexto)
        return request.env

    def _leer_json(self):
        try:
            return json.loads(request.httprequest.get_data())
        except ValueError:
            raise ApiError(400, 'JSON_INVALIDO', "El cuerpo no es un JSON válido.")
