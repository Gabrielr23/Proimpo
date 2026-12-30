/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { OeeScreenNav } from "../nav/oee_nav";
import { loadStore, saveStore } from "./oee_exec";

const KEY = "mrp_oee_close.v1";

function fmt(n) {
    return Math.round(n || 0).toLocaleString("es-CO");
}

/** Pantalla OP por cerrar: las que se pueden o se deben cerrar. Solo consulta. */
export class OeeClose extends Component {
    static template = "mrp_oee_report.OeeClose";
    static props = ["*"];
    static components = { OeeScreenNav };

    setup() {
        this.orm = useService("orm");
        this.fmt = fmt;
        const s = loadStore(KEY);
        this.state = useState({ data: null, loading: true, error: "", area: s.area || "all", search: "", k: "" });
        onWillStart(() => this.load());
        this.timer = setInterval(() => this.load(), 300000);
        onWillUnmount(() => clearInterval(this.timer));
    }

    get params() {
        return { area: this.state.area, search: this.state.search, k: this.state.k };
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("mrp.oee.close", "get_close_data", [this.params]);
            this.state.error = "";
        } catch (e) {
            this.state.error = (e && e.message) || "No se pudieron leer los datos";
        }
        this.state.loading = false;
        saveStore(KEY, { area: this.state.area });
    }

    set(field, value) {
        this.state[field] = value;
        this.load();
    }

    toggleK(k) {
        this.set("k", this.state.k === k ? "" : k);
    }

    onSearch(ev) {
        clearTimeout(this.st);
        const v = ev.target.value;
        this.st = setTimeout(() => this.set("search", v), 400);
    }

    download() {
        const q = encodeURIComponent(JSON.stringify(this.params));
        window.location.href = `/mrp_oee_report/xlsx/close?params=${q}`;
    }
}

registry.category("actions").add("mrp_oee_close", OeeClose);
