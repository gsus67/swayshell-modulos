"""Texts shown by the service and by the control helper, in Spanish and English.

The language comes from the usual locale variables; Spanish is the fallback.
The QML side keeps its own table in Textos.js; tests keep both in step. The texts the launcher
shows before it trusts the package (usage and the refusals of the code check) live in the launcher
and are reused here, so there is one copy of each.
"""
from pantalla_disipador import TEXTOS as TEXTOS_DEL_LANZADOR
from pantalla_disipador import idioma

MENSAJES = {
    "es": {
        **TEXTOS_DEL_LANZADOR["es"],
        "root": "Ejecuta la pantalla LCD CyberPowerPC como tu usuario de escritorio, nunca como root.",
        "log.found": "Pantalla LCD CyberPowerPC: conectada",
        "log.not_found": "Pantalla LCD CyberPowerPC: no encontrada",
        "log.no_permission": "Pantalla LCD CyberPowerPC: sin permiso (ejecuta una vez el script instalar-permisos.sh de la copia autorizada del módulo, la que carga swayshell, no la de tu carpeta de configuración)",
        "log.disconnected": "Pantalla LCD CyberPowerPC: desconectada",
        "error.root": "No se puede ejecutar como root.",
        "error.unidad_enlace": "La unidad de usuario es un enlace simbólico; se rechaza.",
        "error.systemctl_fallo": "systemctl --user ha fallado.",
        "error.tiempo_agotado": "systemctl --user ha tardado demasiado.",
        "error.entrada": "No se puede escribir la unidad de usuario.",
    },
    "en": {
        **TEXTOS_DEL_LANZADOR["en"],
        "root": "Run the CyberPowerPC LCD display service as your desktop user, never as root.",
        "log.found": "CyberPowerPC LCD display:connected",
        "log.not_found": "CyberPowerPC LCD display:not found",
        "log.no_permission": "CyberPowerPC LCD display:no permission (run the instalar-permisos.sh script once, from the trusted copy of the module, the one swayshell loads, not the one in your configuration folder)",
        "log.disconnected": "CyberPowerPC LCD display:disconnected",
        "error.root": "It cannot run as root.",
        "error.unidad_enlace": "The user unit is a symbolic link; it is refused.",
        "error.systemctl_fallo": "systemctl --user failed.",
        "error.tiempo_agotado": "systemctl --user took too long.",
        "error.entrada": "The user unit cannot be written.",
    },
}


def t(clave, entorno=None):
    tabla = MENSAJES[idioma(entorno)]
    return tabla.get(clave) or MENSAJES["es"].get(clave, clave)
