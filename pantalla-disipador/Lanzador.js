.pragma library

// The life of the helper runs of the bar widget, kept free of Qt so tests can drive it. Every run
// has its own number and its own process; the widget passes the effects and forwards the process
// events with the number of the run they belong to:
//   directory()         the folder of the installed module
//   spawn(id, command)  creates (without starting) the process of run id with that command; null if it cannot
//   finish(text, code)  the helper ended (Estado.finish)
//   fail(code)          the run ended without a reply (Estado.fail)
//   changed(launched, watchdogMs)  mirrors the state for the widget's one-shot watchdog timer
// A process offers: running (read it; set it to true to start it), signal(number), collected (what
// it printed so far) and destroy(). This script owns every process it spawned: it starts it, reads
// it, kills it and frees it, once.
// A run ends only once, whatever the order of the events: when the process has exited and its
// output has been read, when the watchdog expires, or when the widget is destroyed. A process the
// watchdog killed may still report its end later; since a new run has a new number and a new
// process, those late events cannot touch it, and the user can launch again right away. Such a
// process is kept apart until it reports its end and is freed then, so it is neither freed while
// it still runs nor freed twice.

// The only helper commands the widget ever runs.
const ACTIONS = {"estado": true, "activar": true, "desactivar": true};
const KILL = 9;

// How the helper ended: its own exit code, or -1 if it did not exit normally (crash or signal).
function exitCode(code, status) {
    return status === 0 ? code : -1;
}

// The folder of this module from the URL QML gives for "." (a local file URL): decoded, without the
// trailing slash; "" if it is not a usable one.
function directory(url) {
    const text = String(url);
    if (text.indexOf("file://") !== 0)
        return "";
    let path = "";
    try {
        path = decodeURIComponent(text.slice("file://".length));
    } catch (e) {
        return "";
    }
    return path.replace(/\/$/, "");
}

// The fixed helper command: absolute interpreter, isolated mode, no bytecode written inside the
// authorized module, no shell. Throws for a folder that is not absolute or an unknown action.
function command(folder, name) {
    if (typeof folder !== "string" || folder.charAt(0) !== "/")
        throw new Error("helper unavailable");
    if (!Object.prototype.hasOwnProperty.call(ACTIONS, name))
        throw new Error("unknown action");
    return ["/usr/bin/python3", "-I", "-B", folder + "/pantalla_disipador.py", name];
}

function create(effects) {
    let launched = false;
    let exited = false;
    let streamed = false;
    let code = 0;
    let watchdog = 0;
    let run = 0;  // The number of the current (or last) run; events of any other run are stale.
    const live = {};  // Run number -> the process of the run in progress.
    const abandoned = {};  // Run number -> a process the watchdog gave up on that has not ended yet.

    function release() {
        launched = false;
        effects.changed(false, watchdog);
    }

    function terminate(id) {
        const process = live[id];
        if (process !== undefined && process.running)
            process.signal(KILL);
    }

    // The process of the run that just ended on its own has already exited: free it now, once.
    function free(id) {
        const process = live[id];
        delete live[id];
        if (process !== undefined)
            process.destroy();
    }

    // The watchdog gave up on the run: free its process now if it is gone, otherwise when it reports its end.
    function abandon(id) {
        const process = live[id];
        delete live[id];
        if (process === undefined)
            return;
        if (process.running)
            abandoned[id] = process;
        else
            process.destroy();
    }

    function maybeFinish() {
        if (launched && exited && streamed) {
            const id = run;
            const process = live[id];
            const text = process !== undefined ? process.collected : "";
            release();
            free(id);
            effects.finish(text, code);
        }
    }

    return {
        busy: function () {
            return launched;
        },

        // The number of the current (or last) run, the one its events must carry.
        runId: function () {
            return run;
        },

        // Only from an explicit user request (Estado.start).
        launch: function (name, watchdogMs) {
            if (launched)
                throw new Error("helper busy");
            const argv = command(effects.directory(), name);
            const id = run + 1;
            run = id;
            exited = false;
            streamed = false;
            code = 0;
            watchdog = watchdogMs;
            launched = true;
            try {
                const process = effects.spawn(id, argv);
                if (process === null || process === undefined)
                    throw new Error("helper unavailable");
                live[id] = process;
                process.running = true;
            } catch (e) {
                launched = false;
                free(id);  // A process that was created but did not start must not be left behind.
                throw e;
            }
            effects.changed(true, watchdog);
        },

        processExited: function (id, exit, status) {
            if (launched && id === run) {
                code = exitCode(exit, status);
                exited = true;
                maybeFinish();
            }
            // Only a process the watchdog gave up on is still here: it has ended now, so free it.
            const gone = abandoned[id];
            delete abandoned[id];
            if (gone !== undefined)
                gone.destroy();
        },

        outputFinished: function (id) {
            if (!launched || id !== run)
                return;
            streamed = true;
            maybeFinish();
        },

        // The helper ends on its own; this only frees one that is stuck, after a time longer than
        // its own worst case (see Estado.js). The run ends now: its process may take a moment to
        // go, and a new launch does not wait for it.
        watchdogExpired: function () {
            if (!launched)
                return;
            const id = run;
            release();
            terminate(id);
            abandon(id);
            effects.fail("tiempo_agotado");
        },

        // The helper goes with the widget; do not leave the panel waiting for it. Its process is a
        // child of the widget, which frees it along with itself, so it is only signalled here.
        destroyed: function () {
            if (!launched)
                return;
            launched = false;  // No changed(): the widget is going away.
            terminate(run);
            effects.fail("interrumpida");
        }
    };
}
