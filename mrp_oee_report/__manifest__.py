# -*- coding: utf-8 -*-
{
    'name': 'OEE por Turno y Tablero OEE',
    'version': '18.0.1.5.1',
    'summary': 'OEE con cascada de minutos (paradas autorizadas, no programadas, '
               'velocidad y calidad) y tablero de planta.',
    'description': """
OEE por Turno y Tablero OEE
===========================

Modelo de minutos (igual al tablero de Access de planta): D = operando / cargado;
R = minutos estándar de lo producido / minutos operando; C = buenas / producidas;
OEE = D x R x C.

* Cada línea de tiempo se reparte entre los turnos del calendario que atraviesa.
* Una línea de más de 12 h no cuenta y pasa a Calidad del registro.
* El reloj de la máquina se cuenta una vez (salvo CT de la lista paralela).
* Estándar: ciclo actual del molde, si no el teórico, si no el de la operación.
* Paradas autorizadas: casilla en el catálogo de motivos de pérdida.
* Datos en tabla actualizada por partes: cada 15 min y con Actualizar se
  recalculan solo los últimos 3 días; actualizar el módulo no recalcula nada
  salvo que cambie el cálculo (entonces el histórico se rehace en segundo plano).
* Botón Recalcular periodo para correcciones más antiguas.
* 1.4: pestaña Horizontal (pantallas de planta): una tarjeta por máquina con
  la OT en proceso, pendientes, buenas, averías, turnos previstos, último
  registro, parciales, OP padre/hijas, FDA. Lee el Seguimiento de tiempo en
  vivo y se refresca sola cada 5 min.
* 1.4.1: solo consulta; solo CT con etiqueta de plástico; una tarjeta por
  máquina (la OT del registro más reciente) y lista de OT dormidas; OEE de la
  OT, estado de la OP, origen, cliente, ciclo y metas; Instrucciones y FDA
  fijables con clic; flechas y rotación de áreas; desplazamiento en laptop.
* 1.5.0: pantallas Ejecución (qué puede arrancar), Proyectos por OV (con
  Excel) y Huecos de registro (con Excel); en la Horizontal, "Ver todas /
  Solo activas" y "Despachar a más tardar" como fecha común.
* 1.5.1: pantalla OP por cerrar (con Excel); alertas de averías con a producir
  frente a buenas y faltante; filtro por decisión de Ejecución en el servidor;
  menú único Informes > Tablero OEE con todas las pantallas debajo.
""",
    'author': 'PROIMPO S.A.S.',
    'category': 'Manufacturing',
    'license': 'LGPL-3',
    'depends': [
        'mrp',
        'mrp_shift_resolver',
        'mrp_mold_management',
    ],
    'data': [
        'security/ir.model.access.csv',
        'views/mrp_oee_report_views.xml',
        'data/oee_params.xml',
        'data/oee_data.xml',
        'data/menu_placement.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'mrp_oee_report/static/src/nav/oee_nav.js',
            'mrp_oee_report/static/src/nav/oee_nav.xml',
            'mrp_oee_report/static/src/nav/oee_nav.scss',
            'mrp_oee_report/static/src/dashboard/oee_dashboard.js',
            'mrp_oee_report/static/src/dashboard/oee_dashboard.xml',
            'mrp_oee_report/static/src/dashboard/oee_dashboard.scss',
            'mrp_oee_report/static/src/floor/oee_floor.js',
            'mrp_oee_report/static/src/floor/oee_floor.xml',
            'mrp_oee_report/static/src/floor/oee_floor.scss',
            'mrp_oee_report/static/src/plan/oee_plan.scss',
            'mrp_oee_report/static/src/plan/oee_exec.js',
            'mrp_oee_report/static/src/plan/oee_exec.xml',
            'mrp_oee_report/static/src/plan/oee_projects.js',
            'mrp_oee_report/static/src/plan/oee_projects.xml',
            'mrp_oee_report/static/src/plan/oee_close.js',
            'mrp_oee_report/static/src/plan/oee_close.xml',
            'mrp_oee_report/static/src/plan/oee_gaps.js',
            'mrp_oee_report/static/src/plan/oee_gaps.xml',
        ],
    },
    'installable': True,
    'application': False,
    'auto_install': False,
}
