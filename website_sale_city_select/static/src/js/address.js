/** @odoo-module **/

import websiteSaleAddress from "@website_sale/js/address";
import { rpc } from "@web/core/network/rpc";

/**
 * Selector Departamento → Municipio en el formulario de dirección de la tienda.
 * Solo actúa cuando el sitio tiene activo «Seleccionar municipio del maestro»
 * (atributo data-shop-city-select en el formulario).
 */
websiteSaleAddress.include({

    init() {
        const form = document.querySelector("form.checkout_autoformat");
        this.shopCitySelect = Boolean(form && form.dataset.shopCitySelect);
        if (this.shopCitySelect) {
            // Si otro módulo (p. ej. una localización) ya pinta un selector de ciudad,
            // se retira para que solo quede uno, filtrado por departamento.
            form.querySelectorAll('select[name="city_id"]:not(.o_shop_city_select)').forEach((el) => {
                const wrapper = el.closest('div[id^="div_"]') || el.parentElement;
                wrapper.remove();
            });
        }
        this._super(...arguments);
        if (this.shopCitySelect) {
            this._shopReorderFields();
        }
    },

    start() {
        const def = this._super(...arguments);
        if (this.shopCitySelect) {
            this.shopCityElement = this.addressForm.querySelector("select.o_shop_city_select");
            this._shopSetupCoverageFilter();
            // Estado inicial según el servidor (la actualización por país llega con retardo).
            this.shopCityActive = Boolean(
                this.shopCityElement && this.shopCityElement.parentElement.style.display !== "none"
            );
        }
        return def;
    },

    async _onChangeState(ev) {
        await this._super(...arguments);
        if (this.shopCitySelect && this.shopCityActive) {
            await this._shopLoadCities();
        }
    },

    async _changeCountry(init = false) {
        await this._super(...arguments);
        if (!this.shopCitySelect || !this.shopCityElement) {
            return;
        }
        // El estándar reubica Ciudad junto al Código postal al cambiar de país.
        this._shopReorderFields();
        const countryId = parseInt(this.addressForm.country_id.value);
        if (!countryId) {
            return;
        }
        const data = await rpc(`/shop/country_info/${countryId}`, { address_type: this.addressType });
        this.shopCityActive = Boolean(data.shop_city_select);
        // Los departamentos del país recién elegido ya se cargaron: aplicar la cobertura.
        (this.shopPruners || []).forEach((apply) => apply());
        const cityInput = this.addressForm.city;
        if (this.shopCityActive) {
            if (cityInput) {
                cityInput.value = "";
                cityInput.required = false;
                this._hideInput("city");
            }
            this.shopCityElement.parentElement.style.display = "";
            if (!init) {
                await this._shopLoadCities();
            } else {
                this.shopCityElement.disabled = !this.addressForm.state_id.value;
            }
        } else {
            this.shopCityElement.value = "";
            this.shopCityElement.required = false;
            this.shopCityElement.parentElement.style.display = "none";
            if (cityInput && (data.fields || []).includes("city")) {
                this._showInput("city");
            }
        }
    },

    /**
     * Orden de los campos: País → Departamento → Ciudad/Municipio → Código postal.
     * Se mueven los elementos en el DOM (no solo visualmente) para que el orden de
     * tabulación coincida con el orden en pantalla.
     */
    _shopReorderFields() {
        const form = document.querySelector("form.checkout_autoformat");
        if (!form) {
            return;
        }
        const ids = ["div_country", "div_state", "div_shop_city_id", "div_city", "div_zip"];
        const blocks = ids.map((id) => form.querySelector(`#${id}`)).filter(Boolean);
        if (blocks.length < 2) {
            return;
        }
        // Punto de inserción: el primero de estos bloques en el documento.
        const first = blocks.reduce((a, b) =>
            a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_PRECEDING ? b : a
        );
        const marker = document.createComment("shop-city-select");
        first.before(marker);
        marker.after(...blocks);
        marker.remove();
    },

    /**
     * Solo departamentos y municipios con cobertura (direcciones de entrega).
     * El servidor ya pinta las listas filtradas; además se podan las opciones que
     * agregue después cualquier otro código (p. ej. al cambiar de país, o la
     * localización colombiana de Enterprise, que recarga todas las ciudades).
     */
    _shopSetupCoverageFilter() {
        const parse = (value) => (value ? new Set(JSON.parse(value).map(String)) : null);
        this.shopAllowedStates = parse(this.addressForm.dataset.shopAllowedStates);
        this.shopAllowedCities = parse(this.addressForm.dataset.shopAllowedCities);
        const prune = (select, allowed, onlyWhenActive) => {
            if (!select || !allowed) {
                return;
            }
            const apply = () => {
                if (onlyWhenActive && !this.shopCityActive) {
                    return;
                }
                [...select.options].forEach((option) => {
                    if (option.value && !allowed.has(option.value)) {
                        option.remove();
                    }
                });
            };
            apply();
            this.shopPruners = this.shopPruners || [];
            this.shopPruners.push(apply);
            this.shopObservers = this.shopObservers || [];
            const observer = new MutationObserver(apply);
            observer.observe(select, { childList: true });
            this.shopObservers.push(observer);
        };
        // Los departamentos se podan solo para países con municipios del maestro.
        prune(this.addressForm.state_id, this.shopAllowedStates, true);
        prune(this.shopCityElement, this.shopAllowedCities, false);
    },

    destroy() {
        (this.shopObservers || []).forEach((observer) => observer.disconnect());
        this._super(...arguments);
    },

    /**
     * Recarga los municipios del departamento seleccionado.
     */
    async _shopLoadCities() {
        const select = this.shopCityElement;
        const stateId = parseInt(this.addressForm.state_id.value);
        select.options.length = 1; // Conserva «Municipio...».
        select.value = "";
        if (!stateId) {
            select.disabled = true;
            return;
        }
        const data = await rpc(`/shop/city_select/state_cities/${stateId}`, {
            covered_only: Boolean(this.shopAllowedCities),
        });
        data.cities.forEach(([id, name]) => select.appendChild(new Option(name, id)));
        select.disabled = false;
    },
});
