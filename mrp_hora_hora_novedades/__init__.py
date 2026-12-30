from . import models


def uninstall_hook(env):
    env['ir.config_parameter'].sudo().search(
        [('key', '=like', 'mrp_hora_hora_novedades.%')]).unlink()
