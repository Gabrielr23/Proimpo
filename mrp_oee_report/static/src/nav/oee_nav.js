/** @odoo-module **/
import { Component } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

// Pantallas del módulo, en el orden en que se recorren con ‹ ›.
// Al construir Mantenimiento y Calidad se agregan aquí.
export const OEE_SCREENS = [
    { key: "oee", label: "Tablero OEE", action: "mrp_oee_report.action_mrp_oee_dashboard" },
    { key: "floor", label: "Horizontal", action: "mrp_oee_report.action_mrp_oee_floor" },
    { key: "exec", label: "Ejecución", action: "mrp_oee_report.action_mrp_oee_exec" },
    { key: "projects", label: "Proyectos", action: "mrp_oee_report.action_mrp_oee_projects" },
    { key: "close", label: "OP por cerrar", action: "mrp_oee_report.action_mrp_oee_close" },
    { key: "gaps", label: "Huecos de registro", action: "mrp_oee_report.action_mrp_oee_gaps" },
];

/** Botones laterales ‹ › para pasar de una pantalla del módulo a otra. */
export class OeeScreenNav extends Component {
    static template = "mrp_oee_report.OeeScreenNav";
    static props = { current: String };

    setup() {
        this.action = useService("action");
    }

    get index() {
        return Math.max(OEE_SCREENS.findIndex((s) => s.key === this.props.current), 0);
    }

    get prev() {
        const n = OEE_SCREENS.length;
        return OEE_SCREENS[(this.index - 1 + n) % n];
    }

    get next() {
        return OEE_SCREENS[(this.index + 1) % OEE_SCREENS.length];
    }

    get show() {
        return OEE_SCREENS.length > 1;
    }

    go(screen) {
        // Sin migas de pan: en una pantalla de planta se navega en círculo.
        this.action.doAction(screen.action, { clearBreadcrumbs: true });
    }
}
