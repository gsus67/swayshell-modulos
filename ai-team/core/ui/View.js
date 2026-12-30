.pragma library
.import "Text.js" as Words

// Lógica del panel sin Qt ni estado, para poder ejecutarla en las pruebas (con node). El panel solo pinta
// y reenvía: qué texto toca, qué se guarda al pulsar y cuándo el campo de modelo vuelve a seguir lo vigente se decide aquí.

const ROLE_IDS = ["plan", "code", "code2", "review", "simple"];
const NO_ROLE = {agent: "", model: "", effort: ""};

function findAgent(agents, id) {
    return agents.find(row => row.id === id) ?? null;
}

// Lo guardado de un papel; si el backend aún no lo ha dado, uno vacío (el panel no lanza errores).
function roleOf(roles, roleId) {
    const role = roles[roleId];
    return role !== null && typeof role === "object" ? role : NO_ROLE;
}

// Programar 2 es opcional: solo está activo mientras el backend lo entrega. Los demás papeles, siempre.
function isActive(roles, roleId) {
    return roleId !== "code2" || roles.code2 !== undefined;
}

// Los avisos de un papel, uno por línea; `other` es el papel con el que se compara.
function roleWarnings(language, warnings, roleId) {
    return warnings.filter(row => row.role === roleId)
        .map(row => Words.code(language, "warning_", row.code, {other: Words.code(language, "role_", row.other)}))
        .join("\n");
}

// Lo que muestra el campo de modelo mientras nadie teclea: el modelo del papel VIGENTE (`role` es el de effectiveRole),
// no el guardado. Con un guardado suyo sin terminar, lo guardado es aún el del agente anterior: mostrarlo dejaría el
// modelo del agente viejo bajo el nuevo, y al salir del campo (o al confirmarse) se guardaría un modelo que el usuario
// nunca tecleó para ese agente.
function shownModel(role) {
    return typeof role.model === "string" ? role.model : "";
}

function effortsOf(agents, agentId) {
    return findAgent(agents, agentId)?.efforts ?? [];
}

// Esfuerzo que se conserva al cambiar de agente; si el nuevo no lo admite, el más cercano.
function keptEffort(agents, agentId, effort) {
    const efforts = effortsOf(agents, agentId);
    return efforts.includes(effort) ? effort : (efforts.includes("high") ? "high" : (efforts[0] ?? effort));
}

// ¿Se puede abrir ese agente? Hace falta que esté instalado y que haya terminal.
function canOpen(agents, agentId, terminal) {
    return findAgent(agents, agentId)?.installed === true && terminal === true;
}

// Aviso de "el esfuerzo va en el nombre del modelo" (solo si el papel aún no tiene modelo).
function needsModelNote(agents, role) {
    return findAgent(agents, role.agent)?.effortInModel === true && role.model === "";
}

// Los papeles se muestran plegados y solo uno desplegado a la vez: pulsar otro lo cambia; pulsar el mismo lo pliega.
function toggledRole(openRole, roleId) {
    return openRole === roleId ? "" : roleId;
}

// Resumen de la línea plegada: "Agente · modelo · esfuerzo" (`role` es lo vigente). Va en dos trozos para que, si no
// cabe, se recorte el primero (el modelo) y el esfuerzo se vea siempre.
function summaryHead(language, agents, role) {
    if (role.agent === "")
        return "";
    const name = findAgent(agents, role.agent)?.name ?? role.agent;
    return [name, shownModel(role) || Words.t(language, "default_model")].join(" · ");
}

function summaryEffort(role) {
    return role.agent === "" ? "" : " · " + role.effort;
}

function roleSummary(language, agents, role) {
    return summaryHead(language, agents, role) + summaryEffort(role);
}

// Abrir un papel: si había un modelo a medio escribir (`edited`), solo cuando su guardado ha salido (`saving`).
function opensAfterCommit(edited, saving) {
    return !edited || saving;
}

// ¿Lleva la línea la marca de aviso? Lo que solo se lee al desplegarla: advertencias o falta de modelo.
function roleMarked(agents, warnings, role, roleId) {
    return warnings.some(row => row.role === roleId) || needsModelNote(agents, role);
}

function roleAccessibleName(language, roleId, summary, marked) {
    const parts = [Words.code(language, "role_", roleId), summary];
    if (marked)
        parts.push(Words.t(language, "has_warnings"));
    return parts.join(", ");
}

function modelLabel(language, roleId) {
    return Words.t(language, "model_for", {role: Words.code(language, "role_", roleId)});
}

// Conmutador del segundo programador: encendido se ve también sin color.
function secondCoderLabel(language, on) {
    return (on ? "✓ " : "") + Words.t(language, "role_code2");
}

// Desplazamiento mínimo para que se vea lo que se enfoca; si es más alto que la vista, se ve su comienzo.
function revealedY(contentY, viewHeight, contentHeight, itemY, itemHeight) {
    const shown = Math.min(itemY, Math.max(contentY, itemY + itemHeight - viewHeight));
    return Math.max(0, Math.min(shown, contentHeight - viewHeight));
}

// Línea de uso de un agente: vacía si aún no hay datos y no se está leyendo.
function usageLine(language, usage, agentId, loading) {
    const row = usage[agentId];
    if (!row)
        return loading ? Words.t(language, "usage_loading") : "";
    if (row.state !== "ok")
        return Words.usageState(language, row.state);
    return Words.usageText(language, row.limits);
}

// Mensaje de la cabecera: el error manda sobre el aviso, y este sobre los estados permanentes.
function banner(language, error, notice, terminal, configInvalid, terminalName) {
    const visible = error !== "" || notice !== "" || !terminal || configInvalid;
    if (!visible)
        return {visible: false, isError: false, text: ""};
    if (error !== "")
        return {visible: true, isError: true, text: Words.code(language, "error_", error, {terminal: terminalName})};
    if (notice !== "")
        return {visible: true, isError: false, text: Words.t(language, notice)};
    if (!terminal)
        return {visible: true, isError: false, text: Words.t(language, "no_terminal", {terminal: terminalName})};
    return {visible: true, isError: false, text: Words.t(language, "config_invalid")};
}

// REGLA DEL CAMPO DE MODELO (la única): un modelo tecleado pertenece al agente vigente en la primera pulsación tras
// enlazar el campo (typedAgent; no se vuelve a anotar hasta enlazarlo otra vez). Mientras nadie teclea, el campo SIGUE
// lo vigente (shownModel). Teclear lo desengancha: lo tecleado se conserva (Actualizar, el guardado de otro papel o el
// rechazo de un guardado que no cambiaba de agente no lo borran) y es lo que se guarda al salir del campo o al pulsar un
// esfuerzo o el mismo agente. Vuelve a seguir lo vigente por siete vías, y solo por ellas: (1) se cambia de agente
// (changesAgent): lo tecleado se descarta y lo enviado es "", que es lo que el campo pasa a mostrar; (2) el backend
// confirma el guardado de ese papel y no se ha vuelto a teclear desde que se envió (followsSaved); (3) se sale del campo
// sin cambio respecto de lo vigente y sin guardado pendiente (unchangedAction); (4) termina una orden y lo vigente es
// otro agente que aquel para el que se tecleó (ownsTyped), porque el cambio de agente se rechazó o no arrancó, o
// Actualizar trae otro agente: lo tecleado se descarta y el campo se enlaza en ese mismo momento; (5) una recomendación
// sustituye los papeles (rolesReplaced): el campo enseña lo recomendado, sea cual sea el agente; (6) la fila se oculta o
// reaparece (segundo programador); (7) se pliega el papel: antes se trata como al salir del campo (lo que se rechace
// después no queda escondido en él). Lo que se teclee después es del agente vigente. Así, mientras el campo tiene texto tecleado, lo vigente es siempre el agente para el
// que se tecleó, y nada tecleado para un agente se guarda con otro.

// ¿Lo tecleado en el campo vale para el agente vigente? Sí si el campo sigue lo vigente (`typedAgent` vacío) o se
// tecleó para ese mismo agente. `role` es lo vigente (effectiveRole).
function ownsTyped(role, typedAgent) {
    return typedAgent === "" || typedAgent === role.agent;
}

// Pulsar un agente en la fila de un papel. `role` es lo vigente (effectiveRole: lo guardado o, con un guardado
// pendiente, lo último enviado), no lo guardado a secas: si no, un segundo clic antes de la confirmación partiría del
// agente y del esfuerzo anteriores y deshacería el primero. `typed` es lo que muestra el campo. El modelo es de cada
// proveedor: al cambiar de agente no se arrastra el anterior ni lo tecleado (el panel vuelve a enlazar el campo, ver
// changesAgent); si se pulsa el que ya está vigente, se guarda lo que muestra el campo (también lo tecleado).
function agentChoice(agents, role, roleId, agentId, typed) {
    return {role: roleId, agent: agentId, model: role.agent === agentId ? typed : "",
        effort: keptEffort(agents, agentId, role.effort)};
}

// ¿Esa elección cambia el agente vigente? Entonces lo tecleado se descarta y el campo vuelve a seguir lo vigente.
function changesAgent(role, choice) {
    return choice.agent !== role.agent;
}

// Pulsar un esfuerzo: `role` es lo vigente (como en agentChoice), así que un esfuerzo pulsado tras cambiar de agente,
// aún sin confirmar, se guarda con ese agente; `typed` es lo que muestra el campo, también lo tecleado y aún no
// confirmado (el agente no cambia, así que ese modelo sigue siendo el suyo).
function effortChoice(role, roleId, typed, effort) {
    return {role: roleId, agent: role.agent, model: typed, effort: effort};
}

// Lo vigente de un papel: lo guardado o, si hay un guardado suyo sin terminar (`saving`), lo último que se envió
// (`lastChoice`). Mientras ese guardado no termina, lo guardado sigue siendo el valor anterior: compararse con él
// perdería lo que el usuario hace después (p. ej. volver a "opus" mientras "opus-2" está en vuelo, o pulsar un
// esfuerzo tras pulsar otro agente). Lo leen TODOS los sitios del panel que muestran o usan el papel: la selección
// visible, la lista de esfuerzos, el aviso del modelo, el campo de modelo mientras nadie teclea (shownModel), abrir el
// agente, los clics de agente y esfuerzo y salir del campo (modelEdit). Lo guardado a secas solo lo lee quien construye
// lo vigente (effective() en el panel, que se lo pasa a esta función).
function effectiveRole(role, saving, lastChoice) {
    if (!saving || lastChoice === null || typeof lastChoice !== "object")
        return role;
    return {agent: lastChoice.agent, model: lastChoice.model, effort: lastChoice.effort};
}

// Al terminar de teclear: solo se guarda si cambió respecto de lo vigente (`role` es el de effectiveRole); si no, o si
// el papel ya no existe (Programar 2 desactivado), null.
function modelEdit(role, roleId, typed) {
    return role.agent === "" || typed === role.model ? null
        : {role: roleId, agent: role.agent, model: typed, effort: role.effort};
}

// Al terminar de teclear sin cambio (modelEdit da null): sin guardado pendiente de ese papel el campo vuelve a
// seguir lo vigente, que entonces es lo guardado ("follow"), para que Actualizar lo muestre y un clic posterior no
// guarde un modelo viejo; con uno pendiente ("adopt") no se enlaza aún (si la confirmación no llega se conservaría
// lo tecleado), pero lo tecleado ya coincide con lo enviado y la confirmación puede restablecer el campo (ver followsSaved).
function unchangedAction(saving) {
    return saving ? "adopt" : "follow";
}

// Además de al cambiar de agente (changesAgent), de descartar lo tecleado para otro agente (ownsTyped) y de una
// recomendación, el campo de un papel vuelve a seguir lo vigente (shownModel) por dos vías: terminar de teclear sin
// cambio y sin guardado pendiente (unchangedAction), o cuando el backend confirma que guardó ESE papel Y el usuario no
// ha vuelto a teclear desde que se envió ese guardado (`edits` cuenta lo tecleado; `sentEdits`, lo que llevaba al enviarlo): si siguió tecleando, lo
// guardado es el valor anterior y pisaría lo nuevo. Actualizar, un set-role rechazado o que no arrancó y los avisos de
// otros papeles no tocan lo tecleado para el agente vigente.
function followsSaved(savedRole, roleId, edits, sentEdits) {
    return savedRole !== "" && savedRole === roleId && edits === sentEdits;
}
