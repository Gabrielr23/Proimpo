# -*- coding: utf-8 -*-
import logging
from odoo import models, api, _

_logger = logging.getLogger(__name__)

# Fórmulas correctas por código de regla
FORMULAS = {
    # v1.3.0: salario integral cotiza sobre el 70% (Art. 18 Ley 100 / Art. 132 CST) y el
    # tope de 25 SMMLV es mensual (v1.3.4: menos lo ya cotizado en el mes).
    'IBC': (
        "smmlv = contract.company_id.smmlv_value\n"
        "# v1.3.3: dias comerciales recortados al contrato (ingresos/retiros en la quincena)\n"
        "dias = payslip._dias_comerciales()\n"
        "base = categories.get('BASIC', 0) + categories.get('DEVSAL', 0)\n"
        "if contract.integral_salary:\n"
        "    base = base * 0.70\n"
        "# v1.3.4: tope de 25 SMMLV MENSUAL: se descuenta el IBC ya liquidado en el mes\n"
        "ibc_prev = 0.0\n"
        "ini_mes = payslip.date_from.replace(day=1)\n"
        "otros = payslip.env['hr.payslip'].search([('employee_id', '=', payslip.employee_id.id), ('id', '!=', payslip.id), ('state', 'in', ('draft', 'verify', 'done', 'paid')), ('date_from', '>=', ini_mes), ('date_to', '<', payslip.date_from)])\n"
        "for s in otros:\n"
        "    ibc_prev += sum(l.total for l in s.line_ids if l.code == 'IBC')\n"
        "tope = max(25.0 * smmlv - ibc_prev, 0.0)\n"
        "# v1.3.1: el piso de 1 SMMLV no aplica a los dias de vacaciones ya pagados (y cotizados)\n"
        "# en un periodo anterior (pago anticipado): el piso es proporcional a los dias pagados aqui.\n"
        "v = payslip._vac_disfrutadas()\n"
        "vac_prev = v['total'] if not v.get('pagar') else 0\n"
        "piso = smmlv / 30.0 * max(min(dias, 30) - vac_prev, 0)\n"
        "result = min(max(base, piso), tope)"
    ),
    'BASE_PREST': (
        "result = categories.get('BASIC', 0) + categories.get('DEVSAL', 0) "
        "+ categories.get('AUXT', 0)"
    ),
    'FSP': "result = payslip._proimpo_fsp(IBC)",
    'SALUD': "result = payslip._proimpo_salud_empleado(IBC)",  # v1.4.0 tramos Ley de Rescate
    'APSALUD': "result = payslip._proimpo_parafiscal(IBC, 0.085, 'APSALUD', categories.get('GROSS', 0.0))",
    'APSENA': "result = payslip._proimpo_parafiscal(IBC, 0.02, 'APSENA', categories.get('GROSS', 0.0))",
    'APICBF': "result = payslip._proimpo_parafiscal(IBC, 0.03, 'APICBF', categories.get('GROSS', 0.0))",
}

# Fórmula de la regla de ajuste del auxilio de transporte (umbral mensual)
# Condiciones que deben forzarse (el umbral se evalua sobre el MES en el helper, no por quincena)
CONDICIONES = {
    'FSP': 'result = not contract.pila_pensionado',
}

TRANSAJU_FORMULA = (
    "result = payslip._proimpo_transporte_ajuste("
    "categories.get('AUXT', 0), "
    "categories.get('BASIC', 0) + categories.get('DEVSAL', 0))"
)


class HrSalaryRule(models.Model):
    _inherit = 'hr.salary.rule'

    @api.model
    def proimpo_reaplicar_reglas(self):
        """Deja IBC, BASE_PREST, FSP, SENA e ICBF con la fórmula correcta de la última
        versión. Se llama al instalar y con la acción 'Re-aplicar reglas PROIMPO'."""
        tocadas = 0
        # Parafiscales con exoneración: la decide el helper mensual (>=10 SMMLV del mes),
        # así que la regla debe calcularse SIEMPRE (sin condición sobre el básico).
        SIN_CONDICION = {'APSALUD', 'APSENA', 'APICBF'}
        for code, formula in FORMULAS.items():
            reglas = self.search([('code', '=', code)])
            vals = {'amount_select': 'code', 'amount_python_compute': formula}
            if code in CONDICIONES:
                vals['condition_select'] = 'python'
                vals['condition_python'] = CONDICIONES[code]
            elif code in SIN_CONDICION:
                vals['condition_select'] = 'none'
            for r in reglas:
                r.write(vals)
                tocadas += 1
        # --- Auxilio de transporte: crear/actualizar TRANSAJU junto a cada TRANS ---
        cat_auxt = self.env['hr.salary.rule.category'].search([('code', '=', 'AUXT')], limit=1)
        for trans in self.search([('code', '=', 'TRANS')]):
            vals = {
                'name': 'Ajuste auxilio de transporte (mes > 2 SMMLV)',
                'code': 'TRANSAJU',
                'sequence': (trans.sequence or 100) + 1,
                'struct_id': trans.struct_id.id,
                'category_id': (cat_auxt.id or trans.category_id.id),
                'type_concept': trans.type_concept or 'earn',
                'condition_select': 'none',
                'amount_select': 'code',
                'amount_python_compute': TRANSAJU_FORMULA,
                'appears_on_payslip': True,
            }
            aju = self.search([('code', '=', 'TRANSAJU'),
                               ('struct_id', '=', trans.struct_id.id)], limit=1)
            if aju:
                aju.write(vals)
            else:
                self.create(vals)
            tocadas += 1

        _logger.info("PROIMPO aportes_mes: %s regla(s) re-aplicada(s).", tocadas)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Re-aplicar reglas PROIMPO'),
                'message': _('Se actualizaron %s regla(s): IBC, base prestaciones, FSP, salud empleador, SENA, ICBF y auxilio de transporte.') % tocadas,
                'type': 'success',
                'sticky': False,
            },
        }
