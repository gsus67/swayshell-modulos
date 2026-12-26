.pragma library

// Texts of the widget and the panel, in Spanish and English. Spanish is the fallback.
const es = {
    "name": "Pantalla LCD CyberPowerPC",
    "tooltip.unchecked": "Pantalla LCD CyberPowerPC: sin comprobar. Pulsa para abrir el panel.",
    "tooltip.active": "Pantalla LCD CyberPowerPC: servicio activo (última comprobación).",
    "tooltip.inactive": "Pantalla LCD CyberPowerPC: servicio inactivo (última comprobación).",
    "tooltip.failed": "Pantalla LCD CyberPowerPC: el servicio ha fallado (última comprobación).",
    "tooltip.not-installed": "Pantalla LCD CyberPowerPC: servicio sin instalar (última comprobación).",
    "tooltip.activating": "Pantalla LCD CyberPowerPC: el servicio está arrancando (última comprobación).",
    "tooltip.deactivating": "Pantalla LCD CyberPowerPC: el servicio se está parando (última comprobación).",
    "tooltip.reloading": "Pantalla LCD CyberPowerPC: el servicio se está recargando (última comprobación).",
    "tooltip.unknown": "Pantalla LCD CyberPowerPC: estado del servicio desconocido (última comprobación).",
    "tooltip.error": "Pantalla LCD CyberPowerPC: no se pudo comprobar.",
    "panel.title": "Pantalla LCD CyberPowerPC",
    "panel.service": "Servicio de usuario",
    "panel.device": "Pantalla USB 5131:2007",
    "panel.unchecked": "Sin comprobar",
    "panel.checking": "Comprobando…",
    "panel.working": "Trabajando…",
    "service.active": "Activo",
    "service.inactive": "Inactivo",
    "service.failed": "Fallido",
    "service.activating": "Arrancando",
    "service.deactivating": "Parando",
    "service.reloading": "Recargando",
    "service.not-installed": "Sin instalar",
    "service.unknown": "Desconocido",
    "device.found": "Conectada",
    "device.not_found": "No encontrada",
    "device.no_permission": "Sin permiso",
    "device.disconnected": "Desconectada",
    "button.activate": "Activar servicio",
    "button.deactivate": "Desactivar servicio",
    "button.refresh": "Comprobar de nuevo",
    "hint.no_permission": "Falta el permiso USB. Ejecuta una vez en una terminal: {command}",
    "hint.no_permission_generic": "Falta el permiso USB. Ejecuta una vez en una terminal el script instalar-permisos.sh de la copia autorizada del módulo (la que carga swayshell, no la de tu carpeta de configuración).",
    "hint.explicit": "Activar instala y arranca un servicio de usuario; desactivar lo para y lo elimina. No se hace nada más por su cuenta.",
    "hint.update": "Antes de actualizar o quitar el módulo, desactiva el servicio: el servicio en marcha no se detiene solo.",
    "error.root": "No se puede ejecutar como root.",
    "error.no_instalado": "El módulo no está instalado en el perfil del usuario.",
    "error.copia_distinta": "La copia instalada no coincide con la autorizada; vuelve a instalar y autorizar el módulo.",
    "error.no_autorizado": "El módulo no está autorizado en swayshell; autorízalo con swayshellctl module trust.",
    "error.unidad_enlace": "La unidad de usuario es un enlace simbólico; se rechaza.",
    "error.systemctl_fallo": "systemctl --user ha fallado.",
    "error.tiempo_agotado": "La acción ha tardado demasiado; pulsa «Comprobar de nuevo» para ver cómo ha quedado.",
    "error.entrada": "No se puede escribir la unidad de usuario.",
    "error.interrumpida": "La acción se interrumpió; pulsa «Comprobar de nuevo» para ver cómo ha quedado.",
    "error.salida_invalida": "Respuesta no válida del ayudante.",
    "error.arranque": "No se pudo lanzar el ayudante."
};

const en = {
    "name": "CyberPowerPC LCD display",
    "tooltip.unchecked": "CyberPowerPC LCD display: not checked. Click to open the panel.",
    "tooltip.active": "CyberPowerPC LCD display: service active (last check).",
    "tooltip.inactive": "CyberPowerPC LCD display: service inactive (last check).",
    "tooltip.failed": "CyberPowerPC LCD display: the service has failed (last check).",
    "tooltip.not-installed": "CyberPowerPC LCD display: service not installed (last check).",
    "tooltip.activating": "CyberPowerPC LCD display: the service is starting (last check).",
    "tooltip.deactivating": "CyberPowerPC LCD display: the service is stopping (last check).",
    "tooltip.reloading": "CyberPowerPC LCD display: the service is reloading (last check).",
    "tooltip.unknown": "CyberPowerPC LCD display: unknown service state (last check).",
    "tooltip.error": "CyberPowerPC LCD display: it could not be checked.",
    "panel.title": "CyberPowerPC LCD display",
    "panel.service": "User service",
    "panel.device": "USB display 5131:2007",
    "panel.unchecked": "Not checked",
    "panel.checking": "Checking…",
    "panel.working": "Working…",
    "service.active": "Active",
    "service.inactive": "Inactive",
    "service.failed": "Failed",
    "service.activating": "Starting",
    "service.deactivating": "Stopping",
    "service.reloading": "Reloading",
    "service.not-installed": "Not installed",
    "service.unknown": "Unknown",
    "device.found": "Connected",
    "device.not_found": "Not found",
    "device.no_permission": "No permission",
    "device.disconnected": "Disconnected",
    "button.activate": "Enable service",
    "button.deactivate": "Disable service",
    "button.refresh": "Check again",
    "hint.no_permission": "The USB permission is missing. Run once in a terminal: {command}",
    "hint.no_permission_generic": "The USB permission is missing. Run the instalar-permisos.sh script from the trusted copy of the module (the one swayshell loads, not the one in your configuration folder) once in a terminal.",
    "hint.explicit": "Enabling installs and starts a user service; disabling stops and removes it. Nothing else happens on its own.",
    "hint.update": "Before updating or removing the module, disable the service: a running service does not stop by itself.",
    "error.root": "It cannot run as root.",
    "error.no_instalado": "The module is not installed in the user profile.",
    "error.copia_distinta": "The installed copy differs from the trusted one; install and trust the module again.",
    "error.no_autorizado": "The module is not trusted in swayshell; trust it with swayshellctl module trust.",
    "error.unidad_enlace": "The user unit is a symbolic link; it is refused.",
    "error.systemctl_fallo": "systemctl --user failed.",
    "error.tiempo_agotado": "The action took too long; press “Check again” to see how it ended.",
    "error.entrada": "The user unit cannot be written.",
    "error.interrumpida": "The action was interrupted; press “Check again” to see how it ended.",
    "error.salida_invalida": "Invalid reply from the helper.",
    "error.arranque": "The helper could not be started."
};

function has(table, key) {
    return Object.prototype.hasOwnProperty.call(table, key) && typeof table[key] === "string";
}

function exists(key) {
    return has(es, key);
}

// The text for prefix.key, or prefix.fallback when there is none (a value the helper or systemd may report).
function pick(prefix, key, fallback, language) {
    return t(exists(prefix + "." + key) ? prefix + "." + key : prefix + "." + fallback, language);
}

// The widget tooltip: the last known state and, if an action was refused while that state still
// holds, why it was refused.
function tooltip(state, errorCode, language) {
    const text = pick("tooltip", state, "unknown", language);
    if (state === "error" || typeof errorCode !== "string" || errorCode === "")
        return text;
    return text + " " + pick("error", errorCode, "salida_invalida", language);
}

// The USB permission hint. The command (with the path of the trusted copy) comes from the helper;
// without it the hint still names the script.
function permissionHint(command, language) {
    if (typeof command === "string" && command !== "")
        return t("hint.no_permission", language, {"command": command});
    return t("hint.no_permission_generic", language);
}

function t(key, language, args) {
    const table = language === "en" ? en : es;
    const message = has(table, key) ? table[key] : has(es, key) ? es[key] : key;
    return message.replace(/\{([a-z]+)\}/g, function (match, name) {
        return args && Object.prototype.hasOwnProperty.call(args, name) ? String(args[name]) : match;
    });
}
