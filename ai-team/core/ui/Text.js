.pragma library

// Textos del módulo: los módulos externos no pueden añadir claves al catálogo del shell.
// es y en deben tener exactamente las mismas claves (lo vigila la prueba del módulo de cada sistema, que lee
// este objeto como JSON: por eso las claves van entre comillas).
const messages = {
    "es": {
        "bar_hint": "AI Team: agentes de IA en la terminal",
        "agents": "Agentes",
        "roles": "Papeles",
        "refresh": "Actualizar",
        "open": "Abrir",
        "not_installed": "No instalado",
        "loading": "Leyendo…",
        "usage_loading": "Leyendo uso…",
        "model": "Modelo (vacío: el de la CLI)…",
        "model_for": "Modelo para {role}",
        "default_model": "por defecto",
        "has_warnings": "con avisos",
        "effort_needs_model": "Este agente incluye el esfuerzo en el nombre del modelo: sin modelo, el esfuerzo no se aplica.",
        "saved": "Guardado.",
        "opened": "Abierto en la terminal.",
        "no_terminal": "Falta {terminal}: instálalo para abrir agentes.",
        "config_invalid": "Los papeles guardados no eran válidos; se muestran los valores por defecto.",
        "role_plan": "Planificar",
        "role_code": "Programar",
        "role_code2": "Segundo programador",
        "role_review": "Revisar",
        "role_simple": "Tareas sencillas",
        "recommend": "Usar lo recomendado",
        "recommended": "Papeles recomendados guardados.",
        "warning_same_model": "{other} usa el mismo modelo: la revisión no es independiente.",
        "warning_maybe_same_model": "{other} puede estar usando el mismo modelo. Escribe un modelo distinto en cada uno.",
        "warning_same_family": "{other} usa el mismo agente, y tienes otro instalado que puede revisar.",
        "error_nothing_to_recommend": "Para recomendar hace falta tener Claude o Codex. Elige los papeles a mano.",
        "used": "{label}: {used} % usado",
        "resets": "reinicia en {time}",
        "usage_needs_credentials": "Uso no disponible: exigiría leer el token de acceso, y este módulo no lo hace.",
        "usage_unsupported": "Esta CLI no ofrece lectura de uso.",
        "usage_failed": "No se pudo leer el uso.",
        "usage_timeout": "La lectura del uso tardó demasiado.",
        "error_invalid_role": "Papel no válido.",
        "error_invalid_agent": "Agente no válido.",
        "error_invalid_model": "Modelo no válido: usa letras, números y . _ : / -",
        "error_invalid_effort": "Ese esfuerzo no existe para el agente elegido.",
        "error_write_failed": "No se pudo guardar la configuración.",
        "error_not_installed": "Ese agente no está instalado.",
        "error_no_terminal": "Falta {terminal} para abrir la terminal.",
        "error_role_other_agent": "El papel usa otro agente.",
        "error_launch_failed": "No se pudo abrir la terminal.",
        "error_unreadable": "No se pudo leer la respuesta del módulo.",
        "error_aborted": "La operación se canceló: tardó demasiado o devolvió demasiada salida.",
        "error_not_started": "No se pudo iniciar la operación; inténtalo de nuevo.",
        "error_internal": "El módulo falló de forma inesperada."
    },
    "en": {
        "bar_hint": "AI Team: AI agents in the terminal",
        "agents": "Agents",
        "roles": "Roles",
        "refresh": "Refresh",
        "open": "Open",
        "not_installed": "Not installed",
        "loading": "Reading…",
        "usage_loading": "Reading usage…",
        "model": "Model (empty: the CLI default)…",
        "model_for": "Model for {role}",
        "default_model": "default",
        "has_warnings": "has warnings",
        "effort_needs_model": "This agent puts the effort in the model name: without a model, the effort is not applied.",
        "saved": "Saved.",
        "opened": "Opened in the terminal.",
        "no_terminal": "{terminal} is missing: install it to open agents.",
        "config_invalid": "The saved roles were not valid; defaults are shown.",
        "role_plan": "Plan",
        "role_code": "Code",
        "role_code2": "Second coder",
        "role_review": "Review",
        "role_simple": "Simple tasks",
        "recommend": "Use recommended",
        "recommended": "Recommended roles saved.",
        "warning_same_model": "{other} uses the same model: the review is not independent.",
        "warning_maybe_same_model": "{other} may be using the same model. Type a different model in each.",
        "warning_same_family": "{other} uses the same agent, and you have another one installed that can review.",
        "error_nothing_to_recommend": "Recommendations need Claude or Codex installed. Choose the roles by hand.",
        "used": "{label}: {used} % used",
        "resets": "resets in {time}",
        "usage_needs_credentials": "Usage unavailable: it would need reading the access token, which this module does not do.",
        "usage_unsupported": "This CLI offers no usage reading.",
        "usage_failed": "Usage could not be read.",
        "usage_timeout": "Reading usage took too long.",
        "error_invalid_role": "Invalid role.",
        "error_invalid_agent": "Invalid agent.",
        "error_invalid_model": "Invalid model: use letters, digits and . _ : / -",
        "error_invalid_effort": "That effort does not exist for the chosen agent.",
        "error_write_failed": "The settings could not be saved.",
        "error_not_installed": "That agent is not installed.",
        "error_no_terminal": "{terminal} is missing, so the terminal cannot be opened.",
        "error_role_other_agent": "The role uses another agent.",
        "error_launch_failed": "The terminal could not be opened.",
        "error_unreadable": "The module's reply could not be read.",
        "error_aborted": "The operation was cancelled: it took too long or returned too much output.",
        "error_not_started": "The operation could not be started; try again.",
        "error_internal": "The module failed unexpectedly."
    }
};

function t(language, key, values) {
    const table = messages[language] || messages.es;
    const text = Object.prototype.hasOwnProperty.call(table, key) ? table[key] : key;
    return text.replace(/\{(\w+)\}/g, (match, name) =>
        values && Object.prototype.hasOwnProperty.call(values, name) ? String(values[name]) : match);
}

// Código estable del backend (con guiones) -> clave de texto.
function code(language, prefix, value, values) {
    return t(language, prefix + String(value).replace(/-/g, "_"), values);
}

function usageState(language, state) {
    const key = String(state).replace(/-/g, "_");
    return t(language, key.startsWith("usage_") ? key : "usage_" + key);
}

function duration(minutes) {
    if (minutes >= 1440)
        return Math.floor(minutes / 1440) + " d " + Math.floor(minutes % 1440 / 60) + " h";
    if (minutes >= 60)
        return Math.floor(minutes / 60) + " h " + (minutes % 60) + " min";
    return Math.max(1, minutes) + " min";
}

function windowLabel(label) {
    return label === "5h" ? "5 h" : label === "7d" ? "7 d" : label;
}

// Título de una ventana de uso; si el agente la reparte por grupos de modelos, lleva el grupo delante.
function windowTitle(item) {
    return (item.group ? item.group + " " : "") + windowLabel(item.label);
}

// Texto de uso de un agente: una línea por ventana si hay grupos; si no, todas en una línea.
function usageText(language, rows) {
    const lines = rows.map(item => t(language, "used", {label: windowTitle(item), used: item.used})
        + (item.resetMinutes !== null && item.resetMinutes !== undefined
            ? " (" + t(language, "resets", {time: duration(item.resetMinutes)}) + ")" : ""));
    return lines.join(rows.some(item => item.group) ? "\n" : " · ");
}
