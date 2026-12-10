/** @odoo-module **/

import { registry } from "@web/core/registry";

/**
 * Verifica el orden en el DOM: cada id debe aparecer después del anterior.
 */
function checkOrder(ids) {
    return {
        content: `Orden de campos: ${ids.join(" → ")}`,
        trigger: "form.checkout_autoformat",
        run: function () {
            const elements = ids.map((id) => document.getElementById(id));
            elements.forEach((el, i) => {
                if (!el) {
                    throw new Error(`No existe #${ids[i]}`);
                }
                if (i && !(elements[i - 1].compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)) {
                    throw new Error(`#${ids[i]} debería ir después de #${ids[i - 1]}`);
                }
            });
        },
    };
}

registry.category("web_tour.tours").add("website_sale_city_select_address", {
    url: "/shop/address",
    steps: () => [
        {
            content: "El país está oculto (envíos internacionales apagados)",
            trigger: "#div_country:not(:visible)",
        },
        checkOrder(["div_country", "div_state", "div_shop_city_id", "div_zip"]),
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

registry.category("web_tour.tours").add("website_sale_city_select_international", {
    url: "/shop/address",
    steps: () => [
        {
            content: "Con envíos internacionales el país es visible",
            trigger: "#div_country:visible select[name='country_id']",
        },
        checkOrder(["div_country", "div_state", "div_shop_city_id", "div_zip"]),
        {
            content: "Elegir un país que no exige ciudades",
            trigger: "select[name='country_id']",
            run: "selectByLabel Otro Tour",
        },
        {
            content: "Se muestra la ciudad en texto y se oculta el municipio",
            trigger: "#div_city:visible input[name='city']",
        },
        {
            content: "Municipio oculto",
            trigger: "#div_shop_city_id:not(:visible)",
        },
        checkOrder(["div_country", "div_state", "div_city", "div_zip"]),
        {
            content: "Volver a Colombia: vuelve el municipio",
            trigger: "select[name='country_id']",
            run: "selectByLabel Colombia Tour",
        },
        {
            trigger: "#div_shop_city_id:visible",
        },
        checkOrder(["div_country", "div_state", "div_shop_city_id", "div_zip"]),
    ],
});

function checkOptions(selector, expected, forbidden) {
    return {
        content: `Opciones de ${selector}`,
        trigger: `${selector}`,
        run: function () {
            const labels = [...this.anchor.options].map((o) => o.text.trim());
            const missing = expected.filter((l) => !labels.some((x) => x.startsWith(l)));
            const extra = forbidden.filter((l) => labels.some((x) => x.startsWith(l)));
            if (missing.length || extra.length) {
                throw new Error(`Faltan: ${missing} | Sobran: ${extra} | Lista: ${labels.join(", ")}`);
            }
        },
    };
}

registry.category("web_tour.tours").add("website_sale_city_select_coverage", {
    // Sin «url»: se abre la URL que indica la prueba (formulario de la dirección de entrega).
    steps: () => [
        { content: "Formulario de entrega", trigger: "form.checkout_autoformat:has(input[name='address_type'][value='delivery'])" },
        checkOptions("select[name='state_id']", ["Valle Cob"], ["Antioquia Cob"]),
        { trigger: "select[name='state_id']", run: "selectByLabel Valle Cob" },
        { trigger: "select.o_shop_city_select:enabled:not(:has(option[value='']:only-child))" },
        checkOptions("select.o_shop_city_select", ["Cali Cob", "Tulua Cob"], ["Buenaventura Cob", "Medellin Cob"]),
        { trigger: "select.o_shop_city_select", run: "selectByLabel Cali Cob" },
        { trigger: "input[name='name']", run: "edit Cliente Cob" },
        { trigger: "input[name='email']", run: "edit cliente.cob@example.com" },
        { trigger: "input[name='phone']", run: "edit 3001234567" },
        { trigger: "input[name='street']", run: "edit Calle 5 # 1-2" },
        { trigger: "#save_address", run: "click", expectUnloadPage: true },
        { trigger: "body:not(:has(.is-invalid))" },
    ],
});
