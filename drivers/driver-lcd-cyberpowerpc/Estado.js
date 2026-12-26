.pragma library

// State shared by the bar widget and the panel. The panel only asks (start); the widget, which
// stays alive while the panel opens and closes, owns the helper process and reports back, so an
// action the user started finishes even if the panel is closed meanwhile.
// "unchecked" until the first report; {"ok": false, "error": code} after a failure, except that a
// refusal before anything changed keeps the last report (error() still tells the refusal).

// Watchdog per action, in milliseconds. The helper limits itself to MAX_CALLS systemctl calls of
// TIMEOUT seconds (control.py); these values must stay above that worst case, so the helper
// always ends on its own and the watchdog only ever frees a helper that is truly stuck.
const WATCHDOG_MS = {"estado": 30000, "activar": 90000, "desactivar": 70000};

// Codes the helper returns when it refused before changing anything: the check itself worked, so
// the last report of the service is still true and stays (see fail).
const REFUSALS = {"root": true, "no_instalado": true, "no_autorizado": true, "copia_distinta": true,
                  "unidad_enlace": true};

let current = {"ok": true, "servicio": "unchecked"};
let running = "";
let failure = "";
// One runner per live widget (several bars or screens may each load one); the newest is tried first.
const runners = [];
const listeners = [];

function get() {
    return current;
}

// The action in progress ("estado", "activar" or "desactivar"), or "".
function action() {
    return running;
}

// The code of the last failure, or "".
function error() {
    return failure;
}

function watchdogMs(name) {
    return Object.prototype.hasOwnProperty.call(WATCHDOG_MS, name) ? WATCHDOG_MS[name] : 0;
}

function notify() {
    for (let i = 0; i < listeners.length; ++i) {
        try {
            listeners[i]();
        } catch (e) {
            // A listener from an unloaded item must not stop the others.
        }
    }
}

function subscribe(listener) {
    if (listeners.indexOf(listener) < 0)
        listeners.push(listener);
}

function unsubscribe(listener) {
    const index = listeners.indexOf(listener);
    if (index >= 0)
        listeners.splice(index, 1);
}

// Each widget registers the function that launches the helper; nothing is launched by registering.
// Registering again moves it to the front. Destroying one widget leaves the others usable.
function setRunner(fn) {
    clearRunner(fn);
    runners.push(fn);
}

function clearRunner(fn) {
    const index = runners.indexOf(fn);
    if (index >= 0)
        runners.splice(index, 1);
}

// The newest runner that accepts the action wins; false if there is none.
function launchWithRunner(name) {
    for (let i = runners.length - 1; i >= 0; --i) {
        try {
            runners[i](name);
            return true;
        } catch (e) {
            // This widget cannot launch it (its helper is busy or unavailable); try the next one.
        }
    }
    return false;
}

// A refusal keeps the last real report of the service; anything else leaves its state unknown.
function fail(code) {
    running = "";
    failure = code;
    if (!(Object.prototype.hasOwnProperty.call(REFUSALS, code) && current.ok === true))
        current = {"ok": false, "error": code};
    notify();
}

// Called only from an explicit user request (opening the panel or a click). One action at a time.
function start(name) {
    if (running !== "" || watchdogMs(name) === 0)
        return false;
    if (runners.length === 0) {
        fail("arranque");
        return false;
    }
    running = name;
    failure = "";
    notify();
    if (!launchWithRunner(name)) {
        fail("arranque");
        return false;
    }
    return true;
}

// The helper ended: text is what it printed, exitCode how it ended (non-zero also when killed).
function finish(text, exitCode) {
    let result = null;
    try {
        result = JSON.parse(text);
    } catch (e) {
        result = null;
    }
    if (result === null || typeof result !== "object" || typeof result.ok !== "boolean") {
        fail(exitCode !== 0 ? "arranque" : "salida_invalida");
    } else if (!result.ok) {
        fail(typeof result.error === "string" ? result.error : "salida_invalida");
    } else if (typeof result.servicio !== "string") {
        fail("salida_invalida");
    } else {
        running = "";
        failure = "";
        current = result;
        notify();
    }
}
