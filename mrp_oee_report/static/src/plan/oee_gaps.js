/** @odoo-module **/
import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { OeeScreenNav } from "../nav/oee_nav";
import { loadStore, saveStore } from "./oee_exec";

const KEY = "mrp_oee_gaps.v1";

/** Pantalla Huecos de registro: tiempo de turno sin ninguna línea de seguimiento. */
export class OeeGaps extends Component {
    static template = "mrp_oee_report.OeeGaps";
    static props = ["*"];
    static components = { OeeScreenNav };

    setup() {
        this.orm = useService("orm");
        const s = loadStore(KEY);
        this.state = useState({
            data: null, loading: true, error: "",
            area: s.area || "inyectoras", date_from: "", date_to: "", min_gap: s.min_gap || 15, machines: [],
        });
        onWillStart(() => this.load());
    }

    get params() {
        return {
            area: this.state.area, date_from: this.state.date_from, date_to: this.state.date_to,
            min_gap: this.state.min_gap, machines: this.state.machines,
        };
    }

    async load() {
        this.state.loading = true;
        try {
            const d = await this.orm.call("mrp.oee.gaps", "get_gaps_data", [this.params]);
            this.state.data = d;
            this.state.date_from = d.date_from;
            this.state.date_to = d.date_to;
            this.state.error = "";
        } catch (e) {
            this.state.error = (e && e.message) || "No se pudieron leer los datos";
        }
        this.state.loading = false;
        saveStore(KEY, { area: this.state.area, min_gap: this.state.min_gap });
    }

    set(field, value) {
        this.state[field] = value;
        if (field === "area") {
            this.state.machines = [];
        }
        this.load();
    }

    download() {
        const q = encodeURIComponent(JSON.stringify(this.params));
        window.location.href = `/mrp_oee_report/xlsx/gaps?params=${q}`;
    }

    style(x) {
        return `left:${x.l}%;width:${Math.max(x.w, 0.2)}%`;
    }
}

registry.category("actions").add("mrp_oee_gaps", OeeGaps);
