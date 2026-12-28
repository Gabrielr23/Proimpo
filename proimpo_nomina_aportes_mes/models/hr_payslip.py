# -*- coding: utf-8 -*-
from odoo import models


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    # ------------------------------------------------------------------
    # Auxiliares para reconciliar contra la 1Q
    # ------------------------------------------------------------------
    def _am_es_2q(self):
        self.ensure_one()
        return bool(self.date_from and self.date_from.day > 15)

    def _am_slip_1q(self):
        """Recibo de la 1Q del mismo empleado y mes."""
        self.ensure_one()
        if not self.date_from:
            return self.browse()
        cands = self.env['hr.payslip'].search([
            ('employee_id', '=', self.employee_id.id),
            ('id', '!=', self.id),
            ('date_from', '>=', self.date_from.replace(day=1)),
            ('date_from', '<=', self.date_from.replace(day=15)),
            ('state', '!=', 'cancel'),
        ])
        if not cands:
            return self.browse()
        # Prefiere: (1) estado mas avanzado, (2) que ya este calculado (tiene lineas),
        # (3) el mas reciente. Asi evita los borradores viejos/vacios pero usa el 1Q
        # aunque quede en borrador, siempre que este calculado.
        rank = {'paid': 3, 'done': 3, 'verify': 2, 'draft': 1}
        slip1 = max(cands, key=lambda s: (rank.get(s.state, 0), 1 if s.line_ids else 0, s.id))
        return self._am_asegurar_calculado(slip1)

    def _am_asegurar_calculado(self, slip1):
        """v1.3.4: si la 1Q existe pero no tiene lineas (se esta recalculando en el
        mismo lote, o se regenero despues de la 2Q), se calcula primero para que
        los helpers mensuales (IBC, FSP, exoneracion, transporte, RTF) la vean."""
        if slip1 and not slip1.line_ids and slip1.state in ('draft', 'verify'):
            try:
                slip1.compute_sheet()
            except Exception:  # noqa: BLE001
                pass
        return slip1

    def compute_sheet(self):
        """v1.3.4: al calcular varios recibos a la vez (lotes 1Q y 2Q juntos) se
        calculan en orden de fecha, para que la 1Q siempre quede liquidada antes
        que la 2Q del mismo mes."""
        if len(self) > 1:
            res = True
            for s in self.sorted(key=lambda s: (s.date_from or s.create_date.date(), s.id)):
                res = super(HrPayslip, s).compute_sheet()
            return res
        return super().compute_sheet()

    def _am_line_total(self, code):
        """Total de una regla (por código) en este recibo ya calculado."""
        self.ensure_one()
        return sum(l.total for l in self.line_ids if l.salary_rule_id.code == code)

    def _proimpo_ibc_mes(self, ibc_quincena):
        """IBC del MES = IBC de esta quincena + IBC de la 1Q (si es 2Q)."""
        self.ensure_one()
        total = ibc_quincena or 0.0
        if self._am_es_2q():
            slip1 = self._am_slip_1q()
            if slip1:
                total += slip1._am_line_total('IBC')
        return total

    # ------------------------------------------------------------------
    # FSP con tramo sobre el IBC del MES (incluye el adicional > 16 SMMLV)
    # ------------------------------------------------------------------
    def _proimpo_fsp(self, ibc_quincena):
        """Devuelve el FSP del período (valor NEGATIVO, deducción), con el tramo
        calculado sobre el IBC del MES y reconciliando lo aplicado en la 1Q."""
        self.ensure_one()
        smmlv = self.contract_id.company_id.smmlv_value or 0.0
        ibc_mes = self._proimpo_ibc_mes(ibc_quincena)
        r = (ibc_mes / smmlv) if smmlv else 0.0
        if 4 <= r < 16:
            p = 0.010
        elif 16 <= r < 17:
            p = 0.012
        elif 17 <= r < 18:
            p = 0.014
        elif 18 <= r < 19:
            p = 0.016
        elif 19 <= r < 20:
            p = 0.018
        elif r >= 20:
            p = 0.020
        else:
            p = 0.0
        fsp_mes = ibc_mes * p
        fsp_1q = 0.0
        if self._am_es_2q():
            slip1 = self._am_slip_1q()
            if slip1:
                fsp_1q = abs(slip1._am_line_total('FSP'))
        return - max(fsp_mes - fsp_1q, 0.0)


    # ==================================================================
    # v1.4.0: LEY DE RESCATE ECONOMICO (PL 328/26 S - 477/26 C, conciliada 21-12-2026)
    # Parametros en Ajustes > Tecnico > Parametros del sistema (clave: valor):
    #   proimpo_rescate.activa          1 = aplicar la ley (interruptor; 0 = reglas 2026)
    #   proimpo_rescate.vigencia        2027-01-01 (fecha desde la que aplica, por date_from)
    #   proimpo_rescate.umbral_exo_sm   3      (SMLMV: hasta aqui exonerado de salud/SENA/ICBF)
    #   proimpo_rescate.marg_salud      0.15   (tarifa marginal sobre el exceso)
    #   proimpo_rescate.marg_sena       0.03
    #   proimpo_rescate.marg_icbf       0.05
    #   proimpo_rescate.salud_tramos    3:0.04;4:0.045;10:0.055;20:0.06;25:0.065
    #                                   (hasta N SMLMV -> tarifa del trabajador, sobre el IBC del mes)
    # Si un parametro no existe se usa el valor por defecto indicado.
    # ==================================================================
    _RESCATE_DEF = {
        'activa': '0', 'vigencia': '2027-01-01', 'umbral_exo_sm': '3',
        'marg_salud': '0.15', 'marg_sena': '0.03', 'marg_icbf': '0.05',
        'salud_tramos': '3:0.04;4:0.045;10:0.055;20:0.06;25:0.065',
    }

    def _rescate_param(self, key):
        icp = self.env['ir.config_parameter'].sudo()
        v = icp.get_param('proimpo_rescate.' + key)
        return (v if v not in (None, False, '') else self._RESCATE_DEF[key]).strip()

    def _rescate_vigente(self):
        """True si la Ley de Rescate aplica a este recibo (interruptor + fecha)."""
        self.ensure_one()
        if self._rescate_param('activa') not in ('1', 'true', 'True', 'si', 'Si'):
            return False
        try:
            from datetime import date as _d
            y, mth, dd = [int(x) for x in self._rescate_param('vigencia').split('-')]
            vig = _d(y, mth, dd)
        except Exception:  # noqa: BLE001
            return False
        return bool(self.date_from and self.date_from >= vig)

    def _rescate_tarifa_salud_trabajador(self, ibc_mes):
        """Tarifa del trabajador segun el IBC del mes en SMLMV (tabla art. 204 Ley 100)."""
        smmlv = self.contract_id.company_id.smmlv_value or 0.0
        r = (ibc_mes / smmlv) if smmlv else 0.0
        tramos = []
        for part in self._rescate_param('salud_tramos').split(';'):
            if ':' in part:
                a, b = part.split(':')
                tramos.append((float(a), float(b)))
        tramos.sort()
        for lim, tasa in tramos:
            if r <= lim + 1e-9:
                return tasa
        return tramos[-1][1] if tramos else 0.04

    def _proimpo_salud_empleado(self, ibc_quincena):
        """Salud del TRABAJADOR (valor NEGATIVO). 2026: 4 % del IBC de la quincena.
        Ley de Rescate: tarifa por tramos sobre el IBC del MES, reconciliando la 1Q."""
        self.ensure_one()
        ibc_quincena = ibc_quincena or 0.0
        if not self._rescate_vigente():
            return - ibc_quincena * 0.04
        ibc_mes = self._proimpo_ibc_mes(ibc_quincena)
        salud_mes = ibc_mes * self._rescate_tarifa_salud_trabajador(ibc_mes)
        ya_1q = 0.0
        if self._am_es_2q():
            slip1 = self._am_slip_1q()
            if slip1:
                ya_1q = abs(slip1._am_line_total('SALUD'))
        return - max(salud_mes - ya_1q, 0.0)

    # ------------------------------------------------------------------
    # Parafiscales / salud empleador: exoneración sobre el IBC del MES
    # ------------------------------------------------------------------
    def _proimpo_devengado_mes(self, dev_quincena):
        """v1.3.6: total devengado del MES (salarial + no salarial + transporte):
        esta quincena + 1Q (si es 2Q), leyendo la categoria GROSS de la 1Q."""
        self.ensure_one()
        total = dev_quincena or 0.0
        if self._am_es_2q():
            slip1 = self._am_slip_1q()
            if slip1:
                total += sum(l.total for l in slip1.line_ids
                             if l.category_id and l.category_id.code == 'GROSS')
        return total

    def _proimpo_parafiscal(self, ibc_quincena, tasa, code_1q, dev_quincena=None):
        """Aporte patronal (SENA/ICBF/salud empleador) con exoneración Art. 114-1.
        v1.3.6: el umbral de 10 SMMLV se evalúa sobre la TOTALIDAD de lo devengado en
        el mes (Decreto 1828/2013 art. 7 y doctrina DIAN: salarial + no salarial +
        auxilio de transporte), no sobre el IBC. El aporte sí se liquida sobre el IBC.
        Si la regla no pasa dev_quincena, se usa el IBC (comportamiento anterior).
        Reconcilia lo aplicado en la 1Q. Devuelve el valor POSITIVO."""
        self.ensure_one()
        smmlv = self.contract_id.company_id.smmlv_value or 0.0
        ibc_mes = self._proimpo_ibc_mes(ibc_quincena)
        if self._rescate_vigente():
            # v1.4.0 Ley de Rescate (art. 114-1 ET reformado): exonerado hasta N SMLMV de
            # BASE DE COTIZACION; por encima se paga la tarifa MARGINAL sobre el exceso.
            umbral = float(self._rescate_param('umbral_exo_sm')) * smmlv
            marg = {'APSALUD': 'marg_salud', 'APSENA': 'marg_sena', 'APICBF': 'marg_icbf'}.get(code_1q)
            tasa_m = float(self._rescate_param(marg)) if marg else tasa
            aporte_mes = max(ibc_mes - umbral, 0.0) * tasa_m
        else:
            dev_mes = self._proimpo_devengado_mes(dev_quincena) if dev_quincena is not None else ibc_mes
            if smmlv and dev_mes < 10.0 * smmlv:
                return 0.0  # exonerado (devenga menos de 10 SMMLV en el mes)
            aporte_mes = ibc_mes * tasa
        ya_1q = 0.0
        if self._am_es_2q():
            slip1 = self._am_slip_1q()
            if slip1:
                ya_1q = slip1._am_line_total(code_1q)
        return max(aporte_mes - ya_1q, 0.0)

    # ------------------------------------------------------------------
    # Auxilio de transporte: se retira si básico + comisiones del MES > 2 SMMLV
    # ------------------------------------------------------------------
    def _proimpo_transporte_ajuste(self, trans_quincena, sal_quincena):
        """Ajuste del auxilio de transporte. En la 2Q, si el ingreso salarial del
        MES (básico + comisiones = BASIC + DEVSAL, 1Q + 2Q) supera 2 SMMLV, retira
        el auxilio de todo el mes (clawback: -2Q y -1Q). En la 1Q no ajusta.
        Devuelve el ajuste (0 o negativo)."""
        self.ensure_one()
        smmlv = self.contract_id.company_id.smmlv_value or 0.0
        if not self._am_es_2q() or not smmlv:
            return 0.0
        slip1 = self._am_slip_1q()
        sal_1q = 0.0
        trans_1q = 0.0
        # v1.3.5: las horas extras y recargos NO cuentan para el tope de 2 SMMLV del
        # auxilio (solo salario basico + variable salarial: comisiones, bonos salariales).
        EXTRAS = ('HED', 'HEN', 'HRN', 'HEDDF', 'HRDDF', 'HENDF', 'HRNDF')
        if slip1:
            sal_1q = sum(l.total for l in slip1.line_ids
                         if l.category_id and l.category_id.code in ('BASIC', 'DEVSAL')
                         and l.code not in EXTRAS)
            trans_1q = slip1._am_line_total('TRANS')
        extras_q = sum(e.total for e in self.earn_ids if e.code in EXTRAS) if 'earn_ids' in self._fields else 0.0
        sal_mes = (sal_quincena or 0.0) - extras_q + sal_1q
        if sal_mes > 2.0 * smmlv:
            return - ((trans_quincena or 0.0) + trans_1q)
        return 0.0
