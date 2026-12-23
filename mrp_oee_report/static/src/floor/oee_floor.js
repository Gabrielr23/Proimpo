/** @odoo-module **/
import { Component, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const STATUS = {
    ok: "A tiempo",
    risk: "En riesgo",
    late: "Retraso",
    close: "Para cerrar",
    setup: "Sin piezas aún",
    wait: "Esperando componentes",
    idle: "Sin producción",
};
const STORE_KEY = "mrp_oee_floor.v1";

function fmt(n) {
    return Math.round(n || 0).toLocaleString("es-CO");
}

function drivePreview(url) {
    // https://drive.google.com/file/d/<id>/view?... -> .../preview
    const m = (url || "").match(/drive\.google\.com\/file\/d\/([^/?#]+)/);
    return m ? `https://drive.google.com/file/d/${m[1]}/preview` : "";
}

export class OeeFloor extends Component {
    static template = "mrp_oee_report.OeeFloor";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");
        let saved = {};
        try {
            saved = JSON.parse(window.localStorage.getItem(STORE_KEY) || "{}");
        } catch {
            saved = {};
        }
        this.state = useState({
            loading: true,
            error: false,
            data: null,
            area: saved.area || "inyectoras",
            machines: saved.machines || [],
            opText: saved.opText || "",
            panel: false,
            hover: null,
            fda: null,
            project: null,
            projectKey: null,
            clock: "",
        });
        this.projectCache = {};
        onWillStart(() => this.load());
        onMounted(() => {
            this.tickClock();
            this.clockTimer = setInterval(() => this.tickClock(), 30000);
            this.schedule();
        });
        onWillUnmount(() => {
            clearInterval(this.clockTimer);
            clearTimeout(this.refreshTimer);
        });
    }

    // ------------------------------------------------------------------ data
    schedule() {
        clearTimeout(this.refreshTimer);
        const secs = (this.state.data && this.state.data.refresh_s) || 300;
        this.refreshTimer = setTimeout(async () => {
            await this.load(true);
            this.schedule();
        }, secs * 1000);
    }

    tickClock() {
        const d = new Date();
        this.state.clock = d.toLocaleTimeString("es-CO", { hour: "2-digit", minute: "2-digit" });
    }

    save() {
        try {
            window.localStorage.setItem(
                STORE_KEY,
                JSON.stringify({ area: this.state.area, machines: this.state.machines, opText: this.state.opText })
            );
        } catch {
            // navegador sin almacenamiento: el filtro solo dura en esta pantalla
        }
    }

    async load(silent = false) {
        if (!silent) {
            this.state.loading = true;
        }
        this.state.error = false;
        try {
            this.state.data = await this.orm.call("mrp.oee.floor", "get_floor_data", [{ area: this.state.area }]);
            this.state.area = this.state.data.area;
            this.projectCache = {};
        } catch (e) {
            this.state.error = (e && e.message) || "No se pudieron cargar los datos.";
        }
        this.state.loading = false;
    }

    // ------------------------------------------------------------------ filtros
    setArea(key) {
        if (key === this.state.area) {
            return;
        }
        this.state.area = key;
        this.state.machines = [];
        this.state.hover = null;
        this.save();
        this.load();
    }

    togglePanel() {
        this.state.panel = !this.state.panel;
    }

    toggleMachine(id) {
        const i = this.state.machines.indexOf(id);
        if (i >= 0) {
            this.state.machines.splice(i, 1);
        } else {
            this.state.machines.push(id);
        }
        this.save();
    }

    allMachines() {
        this.state.machines = [];
        this.save();
    }

    onOpInput(ev) {
        this.state.opText = ev.target.value;
        this.save();
    }

    get opList() {
        return (this.state.opText.match(/\d{3,6}/g) || []);
    }

    get areaLabel() {
        const d = this.state.data;
        const t = d && d.tabs.find((x) => x.key === this.state.area);
        return t ? t.label : "";
    }

    get machineLabel() {
        const sel = this.state.machines;
        if (!sel.length) {
            return "Todas";
        }
        if (sel.length === 1) {
            const m = (this.state.data.machines || []).find((x) => x.id === sel[0]);
            return m ? m.name : "1";
        }
        return `${sel.length} seleccionadas`;
    }

    get cards() {
        const d = this.state.data;
        if (!d) {
            return [];
        }
        let list = d.cards;
        if (this.state.machines.length) {
            list = list.filter((c) => this.state.machines.includes(c.wc_id));
        }
        const ops = this.opList;
        if (ops.length) {
            list = list.filter((c) => !c.idle && ops.some((o) => c.op.includes(o) || (c.rel || "").includes(o)));
        }
        return list;
    }

    get gridClass() {
        const n = this.cards.length;
        return n <= 1 ? "o_floor_grid o_floor_one" : n <= 4 ? "o_floor_grid o_floor_four" : "o_floor_grid";
    }

    // ------------------------------------------------------------------ tarjeta
    statusLabel(c) {
        return STATUS[c.idle ? "idle" : c.status];
    }

    pendLabel(c) {
        if (c.over > 0) {
            return `SOBRE LO PEDIDO · ${Math.round((c.buenas / c.qty) * 100)} %`;
        }
        return c.pend > 0 ? "PENDIENTES" : "COMPLETA";
    }

    pendValue(c) {
        return c.over > 0 ? "+" + fmt(c.over) : fmt(c.pend);
    }

    turnText(c) {
        let t;
        if (!c.exp) {
            t = c.done ? `${c.done} turnos` : "Sin turnos aún";
        } else if (c.done > c.exp) {
            t = `${c.done} turnos (+${c.done - c.exp} extra)`;
        } else {
            t = `Turno ${c.done} de ${c.exp}`;
        }
        return `${t} · registro ${c.last}`;
    }

    segments(c) {
        const total = Math.min(Math.max(c.exp, c.done, 1), 18);
        const out = [];
        for (let k = 0; k < total; k++) {
            out.push({
                k,
                cls: k < c.done ? (c.exp && k >= c.exp ? "seg extra" : "seg done") : "seg todo",
            });
        }
        return out;
    }

    fmt(n) {
        return fmt(n);
    }

    enter(c) {
        this.state.hover = c.key;
    }

    leave() {
        this.state.hover = null;
    }

    // ------------------------------------------------------------------ FDA
    fdaOn(c) {
        this.state.fda = { op: c.op, prod: c.prod, url: c.fda, preview: drivePreview(c.fda) };
    }

    fdaOff() {
        this.state.fda = null;
    }

    // ------------------------------------------------------------------ proyecto
    async projectOn(c) {
        if (c.idle || !c.kind) {
            return;
        }
        this.state.projectKey = c.key;
        if (!this.projectCache[c.mo_id]) {
            this.projectCache[c.mo_id] = await this.orm.call("mrp.oee.floor", "get_project", [c.mo_id]);
        }
        if (this.state.projectKey === c.key) {
            this.state.project = this.projectCache[c.mo_id];
        }
    }

    projectOff() {
        this.state.projectKey = null;
        this.state.project = null;
    }

    openWorkorder(c) {
        if (!c.wo_id) {
            return;
        }
        this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "mrp.workorder",
            res_id: c.wo_id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    fullscreen() {
        const el = document.documentElement;
        if (document.fullscreenElement) {
            document.exitFullscreen();
        } else if (el.requestFullscreen) {
            el.requestFullscreen();
        }
    }
}

registry.category("actions").add("mrp_oee_floor", OeeFloor);
