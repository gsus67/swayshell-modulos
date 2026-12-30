.pragma library

// Lógica pura de la conexión con el backend (sin Qt ni estado), para poder probarla fuera del sistema.

// Códigos de error que fija esta interpretación (los demás llegan del backend). Van declarados aquí, uno por
// constante, para que la prueba del módulo compruebe que cada uno tiene su texto en Text.js.
const ABORTED = "aborted";
const UNREADABLE = "unreadable";

function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
}

// Interpreta la respuesta de una orden del backend. Devuelve {error: código} o los cambios de estado.
// code === -1 es lo que da LocalRunner al cancelar: por plazo o por superar el límite de salida.
function interpret(command, code, data) {
    let result = null;
    try {
        result = JSON.parse(data);
    } catch (parseError) {
        result = null;
    }
    if (!isObject(result))
        return {error: code === -1 ? ABORTED : UNREADABLE};
    if (result.ok !== true)
        return {error: typeof result.error === "string" && result.error !== "" ? result.error : UNREADABLE};
    if (command === "status") {
        if (!Array.isArray(result.agents) || !isObject(result.roles))
            return {error: UNREADABLE};
        return {agents: result.agents, roles: result.roles, terminal: result.terminal === true,
            terminalName: typeof result.terminalName === "string" ? result.terminalName : "",
            configInvalid: result.configInvalid === true, loaded: true};
    }
    if (command === "usage") {
        if (!Array.isArray(result.usage))
            return {error: UNREADABLE};
        const byAgent = {};
        for (const row of result.usage) {
            if (isObject(row) && typeof row.id === "string")
                byAgent[row.id] = row;
        }
        return {usage: byAgent};
    }
    if (command === "set-role") {
        if (!isObject(result.roles))
            return {error: UNREADABLE};
        return {roles: result.roles, notice: "saved"};
    }
    if (command === "launch")
        return {notice: "opened"};
    return {error: UNREADABLE};
}

// ¿Se está leyendo el uso (en curso o en cola)?
function usageLoading(busy, current, queue) {
    return (busy && current.length > 0 && current[0] === "usage")
        || queue.some(args => args[0] === "usage");
}
