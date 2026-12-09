/** @odoo-module **/

import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("website_sale_city_select_address", {
    url: "/shop/address",
    steps: () => [
        {
            content: "El país está oculto (envíos internacionales apagados)",
            trigger: "#div_country:not(:visible)",
        },
        {
            content: "El municipio está deshabilitado hasta elegir departamento",
            trigger: "select.o_shop_city_select:disabled",
        },
        {
            content: "Elegir departamento",
            trigger: "select[name='state_id']",
            run: "selectByLabel Valle Tour",
        },
        {
            content: "Solo se cargan los municipios del departamento elegido",
            trigger: "select.o_shop_city_select:enabled",
            run: function () {
                const labels = [...this.anchor.options].map((option) => option.text.trim());
                if (!labels.includes("Tulua Tour") || labels.includes("Medellin Tour")) {
                    throw new Error("Lista de municipios incorrecta: " + labels.join(", "));
                }
            },
        },
        {
            content: "Elegir municipio",
            trigger: "select.o_shop_city_select:enabled",
            run: "selectByLabel Tulua Tour",
        },
        { trigger: "input[name='name']", run: "edit Cliente Tour" },
        { trigger: "input[name='email']", run: "edit cliente@example.com" },
        { trigger: "input[name='phone']", run: "edit 3001234567" },
        { trigger: "input[name='street']", run: "edit Calle 1 # 2-3" },
        {
            content: "Guardar: el formulario se envía sin errores (sin código postal)",
            trigger: "#save_address",
            run: "click",
            expectUnloadPage: true,
        },
        {
            content: "Salió del formulario de dirección",
            trigger: "body:not(:has(#o_shop_city_id[name='city_id'] ~ .is-invalid))",
        },
    ],
});
