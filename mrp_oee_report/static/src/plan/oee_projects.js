/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { OeeScreenNav } from "../nav/oee_nav";
import { loadStore, saveStore } from "./oee_exec";

const KEY = "mrp_oee_projects.v1";
const FILTERS = [
    ["all", "Todos"],
    ["late", "Vencidos"],
    ["week", "Esta semana (7 días)"],
    ["two", "Próximas 2 semanas"],
    ["close", "Por cerrar"],
    ["nodate", "Sin fecha"],
];

function fmt(n) {
    return Math.round(n || 0).toLocaleString("es-CO");
}

/** Pantalla Proyectos: OP padre con sus hijas, por OV y cliente. Solo consulta. */
export class OeeProjects extends Component {
    static template = "mrp_oee_report.OeeProjects";
    static props = ["*"];
    static components = { OeeScreenNav };

    setup() {
        this.orm = useService("orm");
        this.fmt = fmt;
        this.filters = FILTERS;
        const s = loadStore(KEY);
        this.state = useState({ data: null, loading: true, error: "", filter: s.filter || "all", search: s.search || "" });
        onWillStart(() => this.load());
        this.timer = setInterval(() => this.load(), 300000);
        onWillUnmount(() => clearInterval(this.timer));
    }

    get params() {
        return { filter: this.state.filter, search: this.state.search };
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("mrp.oee.projects", "get_projects_data", [this.params]);
            this.state.error = "";
        } catch (e) {
            this.state.error = (e && e.message) || "No se pudieron leer los datos";
        }
        this.state.loading = false;
        saveStore(KEY, this.params);
    }

    setFilter(f) {
        this.state.filter = f;
        this.load();
    }

    onSearch(ev) {
        clearTimeout(this.st);
        const v = ev.target.value;
        this.st = setTimeout(() => {
            this.state.search = v;
            this.load();
        }, 400);
    }

    download() {
        // El Excel sale con el mismo filtro y búsqueda de la pantalla.
        const q = encodeURIComponent(JSON.stringify(this.params));
        window.location.href = `/mrp_oee_report/xlsx/projects?params=${q}`;
    }

    dueClass(p) {
        if (p.due_kind === "none") {
            return "muted";
        }
        return p.late ? "late" : p.risk ? "risk" : p.days !== null && p.days <= 3 ? "soon" : "";
    }
}

registry.category("actions").add("mrp_oee_projects", OeeProjects);
