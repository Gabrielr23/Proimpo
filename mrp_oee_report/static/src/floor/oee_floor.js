/** @odoo-module **/
import { Component, markup, onMounted, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { OeeScreenNav } from "../nav/oee_nav";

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
    static components = { OeeScreenNav };

    setup() {
        this.orm = useService("orm");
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
            rotate: !!saved.rotate,
            showAll: saved.showAll !== false,
            fdaPinned: false,
            instr: null,
            instrPinned: false,
            dorm: false,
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
            this.clockTimer = setInterval(() => this.tickClock(), 10000);
            this.schedule();
            this.scheduleRotate();
        });
        onWillUnmount(() => {
            clearInterval(this.clockTimer);
            clearTimeout(this.refreshTimer);
            clearTimeout(this.rotateTimer);
        });
        this.instrCache = {};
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
        // Hora militar (24 h): 15:13
        this.state.clock = d.toLocaleTimeString("es-CO", { hour: "2-digit", minute: "2-digit", hour12: false });
    }

    save() {
        try {
            window.localStorage.setItem(
                STORE_KEY,
                JSON.stringify({
                    area: this.state.area,
                    machines: this.state.machines,
                    opText: this.state.opText,
                    rotate: this.state.rotate,
                    showAll: this.state.showAll,
                })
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
            this.state.data = await this.orm.call("mrp.oee.floor", "get_floor_data", [{ area: this.state.area, show_all: this.state.showAll }]);
            this.state.area = this.state.data.area;
            this.projectCache = {};
            this.instrCache = {};
        } catch (e) {
            this.state.error = (e && e.message) || "No se pudieron cargar los datos.";
        }
        this.state.loading = false;
    }

    // ------------------------------------------------------------------ áreas: flechas y rotación
    stepArea(delta) {
        const tabs = (this.state.data && this.state.data.tabs) || [];
        if (!tabs.length) {
            return;
        }
        const i = Math.max(tabs.findIndex((t) => t.key === this.state.area), 0);
        const next = tabs[(i + delta + tabs.length) % tabs.length];
        this.setArea(next.key);
    }

    toggleRotate() {
        this.state.rotate = !this.state.rotate;
        this.save();
        this.scheduleRotate();
    }

    scheduleRotate() {
        clearTimeout(this.rotateTimer);
        if (!this.state.rotate) {
            return;
        }
        const secs = (this.state.data && this.state.data.rotate_s) || 60;
        this.rotateTimer = setTimeout(() => {
            // Con algo fijado en pantalla (FDA, instrucciones, dormidas) no rota.
            if (!this.state.fdaPinned && !this.state.instrPinned && !this.state.dorm && !this.state.panel) {
                this.stepArea(1);
            }
            this.scheduleRotate();
        }, secs * 1000);
    }

    closeAll() {
        this.closePinned();
        this.state.dorm = false;
    }

    toggleShowAll() {
        this.state.showAll = !this.state.showAll;
        this.save();
        this.load();
    }

    toggleDorm() {
        this.state.dorm = !this.state.dorm;
    }

    // ------------------------------------------------------------------ filtros
    setArea(key) {
        if (key === this.state.area) {
            return;
        }
        this.state.area = key;
        this.state.machines = [];
        this.state.hover = null;
        this.state.dorm = false;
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

    prodPct(c) {
        return c.qty ? Math.round((c.buenas / c.qty) * 100) : 0;
    }

    prodText(c) {
        return `${fmt(c.buenas)} producidas de ${fmt(c.qty)} (${this.prodPct(c)} %)`;
    }

    metaText(c) {
        if (!c.ciclo) {
            return "Sin ciclo meta";
        }
        return `Ciclo ${c.ciclo.toLocaleString("es-CO")} s · ${fmt(c.meta_h)}/hora · ${fmt(c.meta_t)}/turno`;
    }

    oeeText(c) {
        return c.oee === null || c.oee === undefined ? "—" : `${Math.round(c.oee)} %`;
    }

    oeeClass(c) {
        if (c.oee === null || c.oee === undefined) {
            return "";
        }
        return c.oee >= 85 ? "good" : c.oee >= 60 ? "warn" : "bad";
    }

    turnText(c) {
        let t;
        if (!c.ciclo) {
            t = c.done ? `${c.done} turno${c.done > 1 ? "s" : ""} con registro` : "Sin turnos aún";
        } else if (!c.exp) {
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
    // Puntero encima: vista previa. Clic: queda fija y grande. Otro clic: se cierra.
    fdaOn(c) {
        if (this.state.fdaPinned || this.state.instrPinned) {
            return;
        }
        this.state.fda = { op: c.op, prod: c.prod, url: c.fda, preview: drivePreview(c.fda) };
    }

    fdaOff() {
        if (!this.state.fdaPinned) {
            this.state.fda = null;
        }
    }

    fdaClick(c) {
        if (this.state.fdaPinned) {
            this.closePinned();
            return;
        }
        this.state.instr = null;
        this.state.instrPinned = false;
        this.state.fda = { op: c.op, prod: c.prod, url: c.fda, preview: drivePreview(c.fda) };
        this.state.fdaPinned = true;
    }

    closePinned() {
        this.state.fdaPinned = false;
        this.state.fda = null;
        this.state.instrPinned = false;
        this.state.instr = null;
    }

    // ------------------------------------------------------------------ instrucciones
    async loadInstr(c) {
        if (!this.instrCache[c.wo_id]) {
            const d = await this.orm.call("mrp.oee.floor", "get_instructions", [c.wo_id]);
            // HTML ya saneado por los campos Html de Odoo (descripción y pasos).
            d.note = markup(d.note || "");
            d.steps = (d.steps || []).map((x, i) => ({ i: i + 1, t: x.t, note: markup(x.note || "") }));
            this.instrCache[c.wo_id] = d;
        }
        return this.instrCache[c.wo_id];
    }

    async instrOn(c) {
        if (this.state.fdaPinned || this.state.instrPinned) {
            return;
        }
        this.instrKey = c.key;
        const data = await this.loadInstr(c);
        if (this.instrKey === c.key && !this.state.instrPinned) {
            this.state.instr = data;
        }
    }

    instrOff() {
        this.instrKey = null;
        if (!this.state.instrPinned) {
            this.state.instr = null;
        }
    }

    async instrClick(c) {
        if (this.state.instrPinned) {
            this.closePinned();
            return;
        }
        this.state.fda = null;
        this.state.fdaPinned = false;
        this.state.instr = await this.loadInstr(c);
        this.state.instrPinned = true;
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
