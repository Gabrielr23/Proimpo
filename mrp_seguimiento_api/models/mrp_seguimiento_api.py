# -*- coding: utf-8 -*-
import re
from datetime import date, datetime, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError

FORMATO_UTC = '%Y-%m-%dT%H:%M:%SZ'
PATRON_UTC = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
PATRON_FECHA = re.compile(r'^\d{4}-\d{2}-\d{2}$')
ZONA_DEFECTO = 'America/Bogota'

CAMPOS = {'hoja_id', 'link_escaneo', 'motivo_anulacion', 'fecha',
          'workorder_id', 'workcenter_id', 'termino_op', 'confirmar_cambio_ct', 'lineas'}
CAMPOS_ANULACION = {'hoja_id', 'link_escaneo', 'motivo_anulacion', 'fecha', 'workorder_id'}
# Una hoja en estos estados ya no recibe datos.
ESTADOS_HOJA_CERRADA = ('cargada', 'anulada')
CAMPOS_LINEA = {'fecha_inicio', 'fecha_fin', 'employee_id', 'cantidad', 'averias', 'loss_id'}
CAMPOS_AVERIA = {'categoria_id', 'cantidad', 'descripcion'}

# Parámetros del sistema (mrp_seguimiento_api.<nombre>): valor inicial.
PARAMETROS = {
    # Con menos de 32 caracteres la API queda apagada (503).
    'token': 'DESACTIVADA',
    # Login del usuario de Odoo que firma las líneas.
    'usuario': 'SIN_CONFIGURAR',
    # 1 = termino_op cierra la operación aunque falten buenas.
    'terminar_con_faltante': '0',
}

ESTADOS_CAMBIO_CT = ('pending', 'waiting', 'ready')


class ApiError(Exception):
    """Error que se devuelve a quien llama, con su código HTTP."""

    def __init__(self, status, codigo, mensaje, linea=None, detalle=None):
        super().__init__(mensaje)
        self.status = status
        self.codigo = codigo
        self.mensaje = mensaje
        self.linea = linea
        self.detalle = detalle


class MrpSeguimientoApi(models.AbstractModel):
    """Lógica de la API. El controlador solo valida el token y responde.

    Reutiliza mrp_averias_execution: el control de calidad, la hoja
    Registro Averías, el total de averías, el acumulado y la
    clasificación por rendimiento los hace ese módulo.
    """
    _name = 'mrp.seguimiento.api'
    _description = "API de Seguimiento de tiempo"

    @api.model
    def _crear_parametros(self):
        """Se ejecuta al instalar y al actualizar. Crea los que falten y
        nunca cambia un valor existente (por ejemplo, puesto a mano). El
        id externo hace que se borren al desinstalar."""
        Parametros = self.env['ir.config_parameter'].sudo()
        for nombre, valor in PARAMETROS.items():
            clave = 'mrp_seguimiento_api.%s' % nombre
            parametro = Parametros.search([('key', '=', clave)], limit=1)
            if not parametro:
                parametro = Parametros.create({'key': clave, 'value': valor})
            self.env['ir.model.data'].sudo()._update_xmlids([{
                'xml_id': 'mrp_seguimiento_api.param_%s' % nombre,
                'record': parametro,
                'noupdate': True,
            }])

    # ------------------------------------------------------------------
    def _cargar(self, datos):
        if isinstance(datos, dict) and datos.get('motivo_anulacion') is not None:
            return self._anular(datos)
        datos = self._validar_estructura(datos)
        hoja = self._hoja(datos)
        orden = self._buscar('mrp.workorder', datos['workorder_id'], "la orden de trabajo")
        # Dos peticiones de la misma orden no se validan a la vez.
        self.env.cr.execute(
            "SELECT id FROM mrp_workorder WHERE id = %s FOR UPDATE", [orden.id])
        avisos = []
        if orden.state in ('done', 'cancel'):
            orden = self._operacion_cerrada(orden, datos['workcenter_id'], avisos)
        descripcion = "HH:%s" % hoja.name
        Productividad = self.env['mrp.workcenter.productivity']
        if Productividad.search_count([('description', '=', descripcion)], limit=1):
            raise ApiError(409, 'HOJA_YA_CARGADA',
                           "Ya hay líneas de la hoja %s en Seguimiento de tiempo." % hoja.name)

        if hoja.workcenter_id.id != datos['workcenter_id']:
            avisos.append(self._aviso(
                'CENTRO_DISTINTO_HOJA',
                "La hoja %s se imprimió para %s; los datos se cargan en el centro "
                "workcenter_id %s." % (hoja.name, hoja.workcenter_id.name, datos['workcenter_id'])))
        orden = self._ajustar_centro(orden, datos['workcenter_id'], avisos, datos, hoja)
        self._validar_lineas(orden, datos['lineas'])
        self._validar_cruces(orden, datos['lineas'], avisos)
        lineas = self._crear_lineas(orden, datos['lineas'], descripcion)

        if orden.state == 'ready':
            orden.write({'state': 'progress'})
        elif orden.state != 'progress':
            avisos.append(self._aviso(
                'ORDEN_NO_INICIADA',
                "El tiempo se cargó, pero la orden no pasó a En proceso porque no "
                "estaba en Listo (estado: %s)." % self._estado(orden)))
        terminada = datos['termino_op'] and self._terminar(orden, avisos)
        fecha = datos['fecha'] or self._fecha_local(min(l['inicio'] for l in datos['lineas']))
        self._cerrar_hoja(hoja, 'cargada', datos['link_escaneo'], orden, fecha, avisos)
        return self._respuesta(hoja, orden, lineas, terminada, avisos)

    # --- hoja hora a hora (print_hora_hora) ---------------------------------
    def _anular(self, datos):
        """Hoja anulada: no lleva líneas. Solo guarda link, motivo y estado."""
        self._sin_campos_extra(datos, CAMPOS_ANULACION)
        motivo = datos.get('motivo_anulacion')
        if not isinstance(motivo, str) or not motivo.strip() or len(motivo) > 500:
            raise ApiError(400, 'CAMPO_INVALIDO',
                           "motivo_anulacion debe ser un texto de 1 a 500 caracteres.")
        datos = {
            'hoja_id': self._entero(datos, 'hoja_id', 1),
            'link_escaneo': self._link(datos),
            'fecha': self._fecha_dia(datos),
            'workorder_id': self._entero(datos, 'workorder_id', 1, obligatorio=False),
        }
        hoja = self._hoja(datos)
        orden = self.env['mrp.workorder']
        if datos['workorder_id']:
            orden = self._buscar('mrp.workorder', datos['workorder_id'], "la orden de trabajo")
        avisos = []
        hoja.motivo_anulacion = motivo.strip()
        self._cerrar_hoja(hoja, 'anulada', datos['link_escaneo'], orden, datos['fecha'], avisos)
        return self._respuesta(hoja, orden, self.env['mrp.workcenter.productivity'], False, avisos)

    def _hoja(self, datos):
        hoja = self._buscar('mrp.hoja.hora', datos['hoja_id'], "la hoja hora a hora")
        # Dos peticiones de la misma hoja no se procesan a la vez.
        self.env.cr.execute("SELECT id FROM mrp_hoja_hora WHERE id = %s FOR UPDATE", [hoja.id])
        hoja.invalidate_recordset(['state'])
        if hoja.state in ESTADOS_HOJA_CERRADA:
            raise ApiError(409, 'HOJA_YA_CARGADA' if hoja.state == 'cargada' else 'HOJA_ANULADA',
                           "La hoja %s ya está %s." % (hoja.name, self._estado(hoja).lower()))
        return hoja

    def _cerrar_hoja(self, hoja, estado, link, orden, fecha, avisos):
        valores = {'state': estado, 'link_escaneo': link}
        if orden:
            valores.update(production_id=orden.production_id.id, workorder_id=orden.id)
        if fecha:
            if hoja.fecha and hoja.fecha != fecha:
                avisos.append(self._aviso(
                    'FECHA_CAMBIADA', "La hoja %s tenía impresa la fecha %s; queda con %s." % (
                        hoja.name, hoja.fecha, fecha)))
            valores['fecha'] = fecha
        hoja.write(valores)

    def _fecha_local(self, momento_utc):
        zona = pytz.timezone(self.env.user.tz or ZONA_DEFECTO)
        return pytz.utc.localize(momento_utc).astimezone(zona).date()

    # --- validación del JSON --------------------------------------------
    def _validar_estructura(self, datos):
        if not isinstance(datos, dict):
            raise ApiError(400, 'JSON_INVALIDO', "El cuerpo debe ser un objeto JSON.")
        self._sin_campos_extra(datos, CAMPOS)
        termino = datos.get('termino_op', False)
        if not isinstance(termino, bool):
            raise ApiError(400, 'CAMPO_INVALIDO', "termino_op debe ser true o false.")
        lineas = datos.get('lineas')
        if not isinstance(lineas, list) or not lineas:
            raise ApiError(400, 'CAMPO_INVALIDO', "lineas debe traer al menos una línea.")
        return {
            'hoja_id': self._entero(datos, 'hoja_id', minimo=1),
            'link_escaneo': self._link(datos),
            'fecha': self._fecha_dia(datos),
            'workorder_id': self._entero(datos, 'workorder_id', minimo=1),
            'workcenter_id': self._entero(datos, 'workcenter_id', minimo=1),
            'termino_op': termino,
            'confirmar_cambio_ct': self._booleano(datos, 'confirmar_cambio_ct'),
            'lineas': [self._validar_estructura_linea(l, n) for n, l in enumerate(lineas, 1)],
        }

    def _validar_estructura_linea(self, linea, numero):
        if not isinstance(linea, dict):
            raise ApiError(400, 'CAMPO_INVALIDO', "Cada línea debe ser un objeto.", numero)
        self._sin_campos_extra(linea, CAMPOS_LINEA, numero)
        averias = linea.get('averias')
        averias = [] if averias is None else averias
        if not isinstance(averias, list):
            raise ApiError(400, 'CAMPO_INVALIDO',
                           "averias debe ser una lista de {categoria_id, cantidad}.", numero)
        detalle = []
        for averia in averias:
            if not isinstance(averia, dict):
                raise ApiError(400, 'CAMPO_INVALIDO',
                               "Cada avería debe ser {categoria_id, cantidad}.", numero)
            self._sin_campos_extra(averia, CAMPOS_AVERIA, numero)
            texto = averia.get('descripcion')
            if texto is not None and not isinstance(texto, str):
                raise ApiError(400, 'CAMPO_INVALIDO', "descripcion debe ser texto.", numero)
            detalle.append({
                'categoria_id': self._entero(averia, 'categoria_id', 1, numero),
                'cantidad': self._entero(averia, 'cantidad', 1, numero),
                'descripcion': texto or False,
            })
        return {
            'numero': numero,
            'inicio': self._fecha(linea, 'fecha_inicio', numero),
            'fin': self._fecha(linea, 'fecha_fin', numero),
            'employee_id': self._entero(linea, 'employee_id', 1, numero),
            'cantidad': self._entero(linea, 'cantidad', 0, numero),
            'averias': detalle,
            'loss_id': self._entero(linea, 'loss_id', 1, numero, obligatorio=False),
        }

    def _sin_campos_extra(self, datos, permitidos, linea=None):
        # Un nombre mal escrito ("employe_id") no debe perderse en silencio.
        extra = sorted(set(datos) - permitidos)
        if extra:
            raise ApiError(400, 'CAMPO_DESCONOCIDO',
                           "Campos no reconocidos: %s." % ", ".join(extra), linea)

    def _entero(self, datos, campo, minimo, linea=None, obligatorio=True):
        valor = datos.get(campo)
        if valor is None and not obligatorio:
            return None
        if type(valor) is not int or not minimo <= valor <= 2147483647:
            raise ApiError(400, 'CAMPO_INVALIDO',
                           "%s debe ser un número entero de %s o más." % (campo, minimo), linea)
        return valor

    def _booleano(self, datos, campo):
        valor = datos.get(campo, False)
        if not isinstance(valor, bool):
            raise ApiError(400, 'CAMPO_INVALIDO', "%s debe ser true o false." % campo)
        return valor

    def _link(self, datos):
        link = datos.get('link_escaneo')
        if not isinstance(link, str) or not link.startswith('https://') or len(link) > 2000 \
                or any(c.isspace() for c in link):
            raise ApiError(400, 'CAMPO_INVALIDO',
                           "link_escaneo es obligatorio: un enlace que empiece por https://.")
        return link

    def _fecha_dia(self, datos):
        valor = datos.get('fecha')
        if valor is None:
            return None
        try:
            if not isinstance(valor, str) or not PATRON_FECHA.match(valor):
                raise ValueError
            return date.fromisoformat(valor)
        except ValueError:
            raise ApiError(400, 'FECHA_INVALIDA',
                           "fecha es la de la hoja, en hora local, con el formato 2026-12-18.")

    def _fecha(self, datos, campo, linea):
        valor = datos.get(campo)
        try:
            if not PATRON_UTC.match(valor):
                raise ValueError
            return datetime.strptime(valor, FORMATO_UTC)
        except (TypeError, ValueError):
            raise ApiError(400, 'FECHA_INVALIDA',
                           "%s debe estar en UTC con el formato 2026-12-18T13:00:00Z." % campo,
                           linea)

    # --- validación contra Odoo -------------------------------------------
    def _buscar(self, modelo, registro_id, nombre, linea=None):
        # sudo solo para saber si existe: el usuario de la API puede no
        # tener permiso de lectura en Empleados.
        registro = self.env[modelo].sudo().browse(registro_id).exists()
        if not registro or ('active' in registro._fields and not registro.active):
            raise ApiError(404, 'NO_EXISTE',
                           "No existe o está archivado: %s con id %s." % (nombre, registro_id),
                           linea)
        return registro.sudo(False)

    def _ajustar_centro(self, orden, workcenter_id, avisos, datos=None, hoja=None):
        """Devuelve la operación donde se carga la hoja.

        Sin cambio de máquina, la misma. Operación sin empezar: le cambia
        el centro (caso A). Operación ya empezada: la API sola no puede;
        el módulo mrp_hora_hora_novedades, si está instalado, extiende
        _resolver_centro_iniciado para los casos B y C.
        """
        if not workcenter_id or workcenter_id == orden.workcenter_id.id:
            return orden
        centro = self._buscar('mrp.workcenter', workcenter_id, "el centro de trabajo")
        if orden.state not in ESTADOS_CAMBIO_CT:
            return self._resolver_centro_iniciado(orden, centro, avisos, datos or {}, hoja)
        anterior = orden.workcenter_id
        orden.write({'workcenter_id': centro.id})
        avisos.append(self._aviso(
            'CENTRO_CAMBIADO', "El centro de trabajo pasó de %s a %s." % (anterior.name, centro.name)))
        self._centro_cambiado(orden, anterior, hoja, avisos)
        return orden

    def _operacion_cerrada(self, orden, workcenter_id, avisos):
        """Operación terminada o cancelada: se rechaza. mrp_hora_hora_novedades
        la cambia por su continuación abierta en esa máquina, si existe."""
        raise ApiError(422, 'ORDEN_CERRADA',
                       "La orden de trabajo %s está terminada o cancelada." % orden.display_name)

    def _resolver_centro_iniciado(self, orden, centro, avisos, datos, hoja):
        raise ApiError(409, 'CENTRO_NO_MODIFICABLE',
                       "La orden está en %s en %s: Odoo ya no permite cambiarla a %s." % (
                           self._estado(orden), orden.workcenter_id.name, centro.name))

    def _centro_cambiado(self, orden, anterior, hoja, avisos):
        """Gancho: caso A hecho. mrp_hora_hora_novedades lo registra."""

    def _validar_lineas(self, orden, lineas):
        tipo_ct = orden.workcenter_id.tipo_centro_trabajo
        plena = self.env['mrp.workcenter.productivity']._perdida_plena()
        limite = fields.Datetime.now() + timedelta(minutes=1)
        for linea in lineas:
            numero = linea['numero']
            if linea['fin'] <= linea['inicio']:
                raise ApiError(422, 'RANGO_INVALIDO',
                               "fecha_fin debe ser posterior a fecha_inicio.", numero)
            if linea['fin'] > limite:
                raise ApiError(422, 'FECHA_FUTURA', "fecha_fin está en el futuro.", numero)
            self._buscar('hr.employee', linea['employee_id'], "el empleado", numero)

            motivo = plena
            if linea['loss_id']:
                motivo = self._buscar('mrp.workcenter.productivity.loss', linea['loss_id'],
                                      "el motivo", numero)
                self._validar_tipo(motivo, tipo_ct, "motivo", numero)
            es_parada = motivo != plena and motivo.loss_type != 'performance'
            piezas = linea['cantidad'] + sum(a['cantidad'] for a in linea['averias'])
            if not piezas and not es_parada:
                raise ApiError(422, 'PARADA_SIN_MOTIVO',
                               "Una línea sin piezas es una parada: loss_id debe ser el "
                               "motivo de la parada.", numero)
            if piezas and es_parada:
                raise ApiError(422, 'PARADA_CON_PIEZAS',
                               "\"%s\" es una parada y no puede llevar piezas. Separar la "
                               "producción y la parada en dos líneas." % motivo.name, numero)
            linea['motivo'] = motivo
            for averia in linea['averias']:
                categoria = self._buscar('mrp.averia.categoria', averia['categoria_id'],
                                         "la categoría de avería", numero)
                self._validar_tipo(categoria, tipo_ct, "categoría de avería", numero)

    def _validar_tipo(self, registro, tipo_ct, nombre, linea):
        tipo = registro.tipo_centro_trabajo
        if tipo and tipo != tipo_ct:
            raise ApiError(422, 'TIPO_CT_DISTINTO',
                           "%s \"%s\" es de otro tipo de centro de trabajo (%s)." % (
                               nombre.capitalize(), registro.name, tipo), linea)

    def _validar_cruces(self, orden, lineas, avisos):
        """Misma regla de Registrar avance: el cruce en la misma orden
        bloquea; con otra orden de la misma máquina, solo avisa."""
        orden_tiempo = sorted(lineas, key=lambda l: l['inicio'])
        for anterior, actual in zip(orden_tiempo, orden_tiempo[1:]):
            if actual['inicio'] < anterior['fin']:
                raise ApiError(409, 'CRUCE_HORARIO',
                               "Se cruza con la línea %s de esta misma petición."
                               % anterior['numero'], actual['numero'])
        ahora = fields.Datetime.now()
        otras = self.env['mrp.workcenter.productivity']
        for linea in lineas:
            cruces = self.env['mrp.workcenter.productivity'].search([
                '|', ('workorder_id', '=', orden.id),
                ('workcenter_id', '=', orden.workcenter_id.id),
                ('date_start', '<', linea['fin']),
                '|', ('date_end', '=', False), ('date_end', '>', linea['inicio']),
            ]).filtered(lambda t: (t.date_end or ahora) > linea['inicio'])
            propia = cruces.filtered(lambda t: t.workorder_id == orden)[:1]
            if propia:
                raise ApiError(409, 'CRUCE_HORARIO',
                               "Se cruza con un tramo ya registrado en esta orden: %s a %s (UTC)." % (
                                   self._texto_fecha(propia.date_start),
                                   self._texto_fecha(propia.date_end) or "abierto"),
                               linea['numero'])
            otras |= cruces
        if otras:
            nombres = sorted({t.workorder_id.display_name or t.loss_id.name for t in otras})
            avisos.append(self._aviso(
                'CRUCE_OTRA_ORDEN',
                "En %s también hay tiempo en ese horario de: %s." % (
                    orden.workcenter_id.name, ", ".join(nombres[:5]))))

    # --- escritura ----------------------------------------------------------
    def _crear_lineas(self, orden, lineas, descripcion):
        Productividad = self.env['mrp.workcenter.productivity']
        registros = Productividad.create([{
            'workorder_id': orden.id,
            'workcenter_id': orden.workcenter_id.id,
            'company_id': orden.company_id.id,
            'employee_id': linea['employee_id'],
            'date_start': linea['inicio'],
            'date_end': linea['fin'],
            'loss_id': linea['motivo'].id,
            'x_studio_cantidad': linea['cantidad'],
            # Sin x_studio_averias: el total lo pone la hoja de averías.
            'x_studio_reporta_averia': bool(linea['averias']),
            'description': descripcion,
        } for linea in lineas])
        for registro, linea in zip(registros, lineas):
            if linea['averias']:
                self._tipificar(registro, linea)
        # El total de averías de la hoja debe estar en la línea antes de
        # clasificar: cuenta en el rendimiento.
        self.env.flush_all()
        # Al crear, mrp_averias_execution no clasifica (solo al editar).
        for registro, linea in zip(registros, lineas):
            registro._clasificar_rendimiento(
                causa=linea['motivo'] if linea['motivo'].loss_type == 'performance' else None)
        return registros

    def _tipificar(self, registro, linea):
        control = registro.x_studio_quality_check_id
        if not control:
            raise ApiError(422, 'SIN_PUNTO_CONTROL',
                           "El producto %s no tiene punto de control de calidad: las averías "
                           "no se pueden tipificar." % (
                               registro.workorder_id.product_id.display_name),
                           linea['numero'])
        hoja = self.env['mrp.averia.linea'].search(
            [('quality_check_id', '=', control.id)], limit=1)
        self.env['mrp.averia.categoria.linea'].create([
            dict(averia, averia_linea_id=hoja.id) for averia in linea['averias']])

    def _terminar(self, orden, avisos):
        """Marcar como hecha, solo la operación: nunca cierra la OF. Si
        Odoo no deja, el tiempo ya cargado se conserva y sale un aviso."""
        buenas = sum(orden.time_ids.mapped('x_studio_cantidad'))
        # Una continuación en otra máquina solo debe lo que no se hizo en la
        # anterior (Cantidad llevada).
        meta = orden.qty_production - orden.qty_reported_from_previous_wo
        con_faltante = self.env['ir.config_parameter'].sudo().get_param(
            'mrp_seguimiento_api.terminar_con_faltante') == '1'
        if buenas < meta and not con_faltante:
            avisos.append(self._aviso(
                'OPERACION_NO_TERMINADA',
                "Faltan piezas: %g buenas de %g. Revisar con el supervisor." % (buenas, meta)))
            return False
        try:
            with self.env.cr.savepoint():
                orden.action_mark_as_done()
        except UserError as error:
            avisos.append(self._aviso(
                'OPERACION_NO_TERMINADA', "Odoo no dejó marcarla como hecha: %s" % error))
            return False
        if orden.state == 'done' and orden.qty_reported_from_previous_wo:
            # Odoo la cierra con la cantidad de la orden: se deja lo que hizo.
            orden.with_context(bypass_duration_calculation=True).write({'qty_produced': buenas})
        return orden.state == 'done'

    # --- respuesta ------------------------------------------------------------
    def _aviso(self, codigo, mensaje):
        return {'codigo': codigo, 'mensaje': mensaje}

    def _estado(self, orden):
        return dict(orden._fields['state']._description_selection(self.env)).get(orden.state)

    def _texto_fecha(self, fecha):
        return fecha.strftime(FORMATO_UTC) if fecha else None

    def _respuesta(self, hoja, orden, lineas, terminada, avisos):
        return {
            'ok': True,
            'hoja': {
                'id': hoja.id,
                'numero': hoja.name,
                'estado': hoja.state,
                'fecha': hoja.fecha and hoja.fecha.isoformat() or None,
                'production_id': hoja.production_id.id or None,
                'link_escaneo': hoja.link_escaneo,
                'motivo_anulacion': hoja.motivo_anulacion or None,
            },
            'orden_trabajo': orden and {
                'id': orden.id,
                'nombre': orden.display_name,
                'estado': orden.state,
                'workcenter_id': orden.workcenter_id.id,
                'centro_trabajo': orden.workcenter_id.name,
                'cantidad_programada': orden.qty_production,
                'buenas_acumuladas': sum(orden.time_ids.mapped('x_studio_cantidad')),
                'averias_acumuladas': sum(orden.time_ids.mapped('x_studio_averias')),
            } or None,
            'operacion_terminada': bool(terminada),
            'lineas': [{
                'id': linea.id,
                'fecha_inicio': self._texto_fecha(linea.date_start),
                'fecha_fin': self._texto_fecha(linea.date_end),
                'cantidad': linea.x_studio_cantidad,
                'averias': linea.x_studio_averias,
                'productividad': linea.loss_id.name,
                'control_calidad_id': linea.x_studio_quality_check_id.id or None,
            } for linea in lineas],
            'avisos': avisos,
        }
