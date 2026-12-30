/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { OeeScreenNav } from "../nav/oee_nav";

export function loadStore(key) {
    try {
        return JSON.parse(window.localStorage.getItem(key) || "{}");
    } catch {
        return {};
    }
}

export function saveStore(key, val) {
    try {
        window.localStorage.setItem(key, JSON.stringify(val));
    } catch {
        // Navegador sin almacenamiento: la pantalla funciona igual, sin recordar filtros.
    }
}

const KEY = "mrp_oee_exec.v1";
export const HORIZONS = [
    ["late", "Vencidas"],
    ["week", "7 días"],
    ["two", "14 días"],
    ["month", "30 días"],
    ["all", "Todas"],
];

/** Pantalla Ejecución: la operación siguiente de cada OP y si puede arrancar. Solo consulta. */
export class OeeExec extends Component {
    static template = "mrp_oee_report.OeeExec";
    static props = ["*"];
    static components = { OeeScreenNav };

    setup() {
        this.orm = useService("orm");
        const s = loadStore(KEY);
        this.horizons = HORIZONS;
        this.state = useState({
            data: null, loading: true, error: "",
            area: s.area || "all", horizon: s.horizon || "two", search: s.search || "", dk: "",
        });
        onWillStart(() => this.load());
        this.timer = setInterval(() => this.load(), 300000);
        onWillUnmount(() => clearInterval(this.timer));
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("mrp.oee.exec", "get_exec_data", [{
                area: this.state.area, horizon: this.state.horizon, search: this.state.search,
                dk: this.state.dk,
            }]);
            this.state.error = "";
        } catch (e) {
            this.state.error = (e && e.message) || "No se pudieron leer los datos";
        }
        this.state.loading = false;
        saveStore(KEY, { area: this.state.area, horizon: this.state.horizon, search: this.state.search });
    }

    set(field, value) {
        this.state[field] = value;
        this.load();
    }

    onSearch(ev) {
        clearTimeout(this.st);
        const v = ev.target.value;
        this.st = setTimeout(() => this.set("search", v), 400);
    }

    toggleDk(dk) {
        // El filtro por decisión se aplica en el servidor (antes del corte de 400 filas).
        this.state.dk = this.state.dk === dk ? "" : dk;
        this.load();
    }

    get rows() {
        const d = this.state.data;
        if (!d) {
            return [];
        }
        return d.rows;
    }

    dueClass(r) {
        if (r.due_kind === "none") {
            return "muted";
        }
        return r.late ? "late" : r.risk ? "risk" : r.days <= 3 ? "soon" : "";
    }
}

registry.category("actions").add("mrp_oee_exec", OeeExec);
