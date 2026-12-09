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
    },

    start() {
        const def = this._super(...arguments);
        if (this.shopCitySelect) {
            this.shopCityElement = this.addressForm.querySelector("select.o_shop_city_select");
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
        const countryId = parseInt(this.addressForm.country_id.value);
        if (!countryId) {
            return;
        }
        const data = await rpc(`/shop/country_info/${countryId}`, { address_type: this.addressType });
        this.shopCityActive = Boolean(data.shop_city_select);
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
        const data = await rpc(`/shop/city_select/state_cities/${stateId}`, {});
        data.cities.forEach(([id, name]) => select.appendChild(new Option(name, id)));
        select.disabled = false;
    },
});
