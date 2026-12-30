# -*- coding: utf-8 -*-
from markupsafe import Markup

from odoo import Command, fields, models
from odoo.exceptions import UserError

from odoo.addons.mrp_seguimiento_api.models.mrp_seguimiento_api import ApiError

from .setup import PARAM_BLOQUEO

# Hojas que todavía pueden traer datos de la máquina anterior.
ESTADOS_HOJA_SIN_CARGAR = ('impresa',)


class MrpSeguimientoApi(models.AbstractModel):
    """Cambio de máquina con la operación ya iniciada (casos B y C).

    La API llama a _resolver_centro_iniciado cuando la hoja trae otro centro
    de trabajo y Odoo ya no deja cambiarlo (operación En proceso). Todo corre
    dentro del mismo savepoint de la carga: si algo falla después (una línea
    mal, un control de calidad pendiente), no queda nada hecho.
    """
    _inherit = 'mrp.seguimiento.api'

    # --- caso A: registrar ---------------------------------------------------
    def _centro_cambiado(self, orden, anterior, hoja, avisos):
        super()._centro_cambiado(orden, anterior, hoja, avisos)
        novedad = self._registrar_novedad(
            'a', hoja, orden, orden, anterior, orden.workcenter_id,
            llevada=orden.qty_reported_from_previous_wo,
            pendiente=orden.qty_remaining)
        avisos[-1]['novedad'] = novedad.name

    # --- operación ya reemplazada ------------------------------------------
    def _operacion_cerrada(self, orden, workcenter_id, avisos):
        """Hoja de la máquina nueva que llega con la operación vieja (ya
        cerrada en C o cancelada en B): se carga en la que quedó abierta."""
        centro = self.env['mrp.workcenter'].browse(workcenter_id).exists()
        continuacion = centro and self._continuacion_abierta(orden, centro)
        if not continuacion:
            return super()._operacion_cerrada(orden, workcenter_id, avisos)
        return self._usar_continuacion(continuacion, centro, avisos)

    def _usar_continuacion(self, continuacion, centro, avisos):
        self.env.cr.execute(
            "SELECT id FROM mrp_workorder WHERE id = %s FOR UPDATE", [continuacion.id])
        avisos.append(self._aviso(
            'CONTINUACION_EXISTENTE',
            "La orden ya tiene la operación %s abierta en %s: la hoja se carga ahí." % (
                continuacion.display_name, centro.name)) | {'workorder_id': continuacion.id})
        return continuacion

    # --- casos B y C ---------------------------------------------------------
    def _resolver_centro_iniciado(self, orden, centro, avisos, datos, hoja):
        continuacion = self._continuacion_abierta(orden, centro)
        if continuacion:
            return self._usar_continuacion(continuacion, centro, avisos)

        vacias = orden.time_ids.filtered(self._es_linea_vacia)
        con_datos = orden.time_ids - vacias
        caso = 'c' if con_datos else 'b'
        buenas = sum(con_datos.mapped('x_studio_cantidad')) if caso == 'c' else 0.0
        base = orden.qty_production - orden.qty_reported_from_previous_wo
        llevada = orden.qty_reported_from_previous_wo + buenas
        pendiente = max(orden.qty_production - llevada, 0.0)
        detalle = {
            'caso': caso.upper(),
            'workorder_id': orden.id,
            'operacion': orden.display_name,
            'centro_actual': {'id': orden.workcenter_id.id, 'nombre': orden.workcenter_id.name},
            'centro_nuevo': {'id': centro.id, 'nombre': centro.name},
            'buenas_anteriores': buenas,
            'cantidad_llevada': llevada,
            'pendiente': pendiente,
            'lineas_vacias': len(vacias),
            'lineas_con_datos': len(con_datos),
        }

        if caso == 'c' and pendiente <= 0:
            raise ApiError(
                422, 'OPERACION_YA_COMPLETA',
                "%s ya tiene %g buenas de %g en %s: no falta nada para producir en %s. "
                "Revisar con el supervisor." % (
                    orden.display_name, buenas, base, orden.workcenter_id.name, centro.name),
                detalle=detalle)
        if caso == 'c' and self._bloqueo_activo():
            pendientes = self._hojas_sin_cargar(orden, hoja)
            if pendientes:
                detalle['hojas_sin_cargar'] = pendientes.mapped('name')
                raise ApiError(
                    409, 'HOJAS_PENDIENTES_CT_ANTERIOR',
                    "Antes de pasar a %s hay que cargar o anular las hojas de %s de esta "
                    "orden: %s." % (centro.name, orden.workcenter_id.name,
                                    ", ".join(pendientes.mapped('name'))),
                    detalle=detalle)
        if not datos.get('confirmar_cambio_ct'):
            raise ApiError(409, 'CAMBIO_CT_POR_CONFIRMAR', self._texto_confirmacion(
                caso, orden, centro, buenas, pendiente, len(vacias)), detalle=detalle)

        anterior = orden.workcenter_id
        copia = self._borrar_lineas_vacias(vacias)
        nueva = self._crear_operacion(orden, centro, caso, llevada, pendiente, base)
        if caso == 'b':
            orden.action_cancel()
        else:
            self._cerrar_operacion_anterior(orden, buenas)

        novedad = self._registrar_novedad(
            caso, hoja, orden, nueva, anterior, centro, buenas=buenas, llevada=llevada,
            pendiente=pendiente, borradas=len(vacias), copia=copia)
        self._nota(orden.production_id, caso, orden, nueva, anterior, centro, buenas,
                   pendiente, hoja, novedad)
        if caso == 'b':
            mensaje = ("%s estaba En proceso en %s sin piezas: se borraron %s líneas vacías, se "
                       "canceló y se creó en %s." % (orden.display_name, anterior.name,
                                                     len(vacias), centro.name))
        else:
            mensaje = ("%s se cerró en %s con %g buenas; la continuación en %s queda por %g." % (
                orden.display_name, anterior.name, buenas, centro.name, pendiente))
        avisos.append(self._aviso(
            'OPERACION_REEMPLAZADA' if caso == 'b' else 'OPERACION_CONTINUADA', mensaje) | {
                'novedad': novedad.name, 'workorder_anterior_id': orden.id,
                'workorder_id': nueva.id})
        return nueva

    # --- reglas ----------------------------------------------------------------
    def _es_linea_vacia(self, linea):
        """Sin buenas, sin averías y sin una parada tipificada. Son las de
        Iniciar / Pausar, o las que crea Odoo al escribir la Duración real:
        quedan como "Tiempo de productividad plena" sin piezas."""
        if linea.x_studio_cantidad or linea.x_studio_averias:
            return False
        motivo = linea.loss_id
        if not motivo:
            return True
        return motivo.loss_type in ('productive', 'performance') and not motivo.tipo_centro_trabajo

    def _continuacion_abierta(self, orden, centro):
        return self.env['mrp.workorder'].search([
            ('production_id', '=', orden.production_id.id),
            ('operation_id', '=', orden.operation_id.id),
            ('workcenter_id', '=', centro.id),
            ('state', 'not in', ('done', 'cancel')),
            ('id', '!=', orden.id),
        ], limit=1)

    def _bloqueo_activo(self):
        valor = self.env['ir.config_parameter'].sudo().get_param(PARAM_BLOQUEO)
        return str(valor).lower() in ('true', '1')

    def _hojas_sin_cargar(self, orden, hoja):
        return self.env['mrp.hoja.hora'].sudo().search([
            ('state', 'in', ESTADOS_HOJA_SIN_CARGAR),
            ('id', '!=', hoja.id if hoja else 0),
            '|', ('workorder_id', '=', orden.id),
            '&', ('production_id', '=', orden.production_id.id),
            ('workcenter_id', '=', orden.workcenter_id.id),
        ], order='name')

    def _texto_confirmacion(self, caso, orden, centro, buenas, pendiente, vacias):
        if caso == 'b':
            return ("%s está En proceso en %s pero sin piezas ni paradas tipificadas. Al "
                    "confirmar: se borran %s líneas vacías, se cancela y se crea en %s. "
                    "Reenviar con confirmar_cambio_ct: true." % (
                        orden.display_name, orden.workcenter_id.name, vacias, centro.name))
        return ("%s ya trabajó en %s (%g buenas). Al confirmar: se cierra ahí con %g y se "
                "crea la continuación en %s por %g. Reenviar con confirmar_cambio_ct: true." % (
                    orden.display_name, orden.workcenter_id.name, buenas, buenas,
                    centro.name, pendiente))

    # --- acciones --------------------------------------------------------------
    def _borrar_lineas_vacias(self, vacias):
        """Copia legible de lo que se borra, para la novedad. Los controles de
        calidad de esas líneas no tienen averías (si no, no serían vacías)."""
        copia = "\n".join(
            "%s → %s · %s · %s" % (
                self._texto_fecha(l.date_start), self._texto_fecha(l.date_end) or "abierta",
                l.loss_id.name or "sin motivo",
                l.employee_id.name or l.user_id.name or "")
            for l in vacias.sorted('date_start'))
        controles = vacias.mapped('x_studio_quality_check_id').sudo()
        vacias.unlink()
        controles.filtered(lambda c: not c.averia_detalle_ids).unlink()
        return copia

    def _crear_operacion(self, orden, centro, caso, llevada, pendiente, base):
        """Operación nueva en la misma orden de fabricación, en el lugar de la
        anterior. skip_confirm: Odoo no rehace la cadena de toda la orden."""
        produccion = orden.production_id
        nombre = orden.name if caso == 'b' else "%s (continuación de %s)" % (
            orden.name, orden.workcenter_id.name)
        duracion = orden.duration_expected
        if caso == 'c' and base > 0:
            duracion = orden.duration_expected * pendiente / base
        nueva = self.env['mrp.workorder'].with_context(skip_confirm=True).create({
            'name': nombre,
            'production_id': produccion.id,
            'operation_id': orden.operation_id.id,
            'workcenter_id': centro.id,
            'product_uom_id': orden.product_uom_id.id,
            # Secuencia libre al crear (si se repite, Odoo renumera toda la
            # orden); después toma la de la anterior.
            'sequence': max(produccion.workorder_ids.mapped('sequence') or [0]) + 1,
            'duration_expected': duracion,
            'qty_reported_from_previous_wo': llevada,
        })
        nueva.write({
            'sequence': orden.sequence,
            'blocked_by_workorder_ids': [Command.set(orden.blocked_by_workorder_ids.ids)],
        })
        for siguiente in orden.needed_by_workorder_ids:
            cambios = [Command.link(nueva.id)]
            if caso == 'b':
                cambios.append(Command.unlink(orden.id))
            siguiente.blocked_by_workorder_ids = cambios
        # Los componentes pasan a la nueva: al cerrar o cancelar la anterior,
        # Odoo no los da por consumidos con la cantidad completa.
        movimientos = (orden.move_raw_ids | orden.move_finished_ids).filtered(
            lambda m: m.state not in ('done', 'cancel'))
        movimientos.write({'workorder_id': nueva.id})
        nueva.write({'state': 'progress'})
        return nueva

    def _cerrar_operacion_anterior(self, orden, buenas):
        try:
            with self.env.cr.savepoint():
                orden.action_mark_as_done()
        except UserError as error:
            raise ApiError(
                422, 'OPERACION_ANTERIOR_NO_CIERRA',
                "No se pudo cerrar %s en %s: %s No se guardó nada." % (
                    orden.display_name, orden.workcenter_id.name, error))
        # Odoo la cierra con la cantidad de la orden si no tiene producido:
        # se deja lo que de verdad hizo.
        orden.with_context(bypass_duration_calculation=True).write({'qty_produced': buenas})

    def _registrar_novedad(self, caso, hoja, origen, nueva, centro_origen, centro_nuevo,
                           buenas=0.0, llevada=0.0, pendiente=0.0, borradas=0, copia=False):
        return self.env['mrp.hora.hora.novedad'].sudo().create({
            'tipo': caso,
            'hoja_id': hoja.id if hoja else False,
            'production_id': origen.production_id.id,
            'workorder_origen_id': origen.id,
            'workorder_nuevo_id': nueva.id,
            'workcenter_origen_id': centro_origen.id,
            'workcenter_nuevo_id': centro_nuevo.id,
            'buenas_anteriores': buenas,
            'cantidad_llevada': llevada,
            'pendiente': pendiente,
            'lineas_borradas': borradas,
            'detalle_borradas': copia or False,
            'usuario_id': self.env.user.id,
        })

    def _nota(self, produccion, caso, orden, nueva, anterior, centro, buenas, pendiente,
              hoja, novedad):
        if caso == 'b':
            texto = Markup("<b>%s</b> · %s: iniciada en %s sin piezas, cancelada y creada en %s. Hoja %s.")
            valores = (novedad.name, orden.name, anterior.name, centro.name,
                       hoja.name if hoja else "-")
        else:
            texto = Markup("<b>%s</b> · %s: cerrada en %s con %g buenas. Continuación en %s por %g. Hoja %s.")
            valores = (novedad.name, orden.name, anterior.name, buenas, centro.name, pendiente,
                       hoja.name if hoja else "-")
        # Nota interna: no necesita correo del usuario de la API (message_post
        # falla si no lo tiene).
        produccion._message_log(body=texto % valores)
