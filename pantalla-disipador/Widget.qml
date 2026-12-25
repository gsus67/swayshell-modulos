import QtQuick
import Quickshell.Io
import qs.core
import "Textos.js" as Textos
import "Estado.js" as Estado
import "Lanzador.js" as Lanzador

// Shows the last report the user asked for. Loading it starts nothing: no helper process exists, there
// is no timer running and no lookup. The panel (opened by the user) asks for a report or an action;
// this widget, which outlives the panel, runs the helper and keeps the result, so an action finishes
// and shows up even if the panel is closed meanwhile. Everything about a run (its command, the event
// order, the exit code, the watchdog, late events of a killed helper, starting, killing and freeing
// each process exactly once, destruction) lives in Lanzador.js, where tests exercise it; this file
// only creates the process objects it is asked for, forwards their events and supplies the timer.
BarModule {
    id: widget

    property var report: Estado.get()
    property string errorCode: Estado.error()
    // Mirrors of the run in progress (Lanzador.js); only the instance that launched the helper sets them.
    property bool launched: false
    property int watchdog: 0

    readonly property string moduleDirectory: Lanzador.directory(Qt.resolvedUrl("."))
    readonly property string serviceState: report.ok === true ? report.servicio : "error"
    readonly property var subscriber: function () {
        widget.report = Estado.get();
        widget.errorCode = Estado.error();
    }
    // Every run gets its own process, so a helper the watchdog killed and a new launch never share
    // one. Lanzador.js starts it, reads it, kills it and frees it; createObject gives null if the
    // process cannot be made, which Lanzador.js turns into a failed launch.
    readonly property var run: Lanzador.create({
        "directory": function () { return widget.moduleDirectory; },
        "spawn": function (id, command) { return helperFactory.createObject(widget, {"runId": id, "command": command}); },
        "finish": function (text, code) { Estado.finish(text, code); },
        "fail": function (code) { Estado.fail(code); },
        "changed": function (launched, watchdogMs) {
            widget.watchdog = watchdogMs;
            widget.launched = launched;
        }
    })
    readonly property var runner: function (name) { widget.run.launch(name, Estado.watchdogMs(name)); }

    icon: Icons.glyph("temperature") || "T"
    visualState: serviceState === "active" ? "active"
                 : serviceState === "failed" || serviceState === "error" ? "warning" : ""
    tooltip: Textos.tooltip(serviceState, errorCode, I18n.selectedLanguage)

    // One-shot, only while a helper the user asked for runs.
    Timer {
        interval: widget.watchdog
        repeat: false
        running: widget.launched
        onTriggered: widget.run.watchdogExpired()
    }

    // One helper process, made only when a run asks for it (the "spawn" above) and started only by
    // Lanzador.launch, which a user request (Estado.start) alone can reach. Its command comes from
    // Lanzador.command: fixed, without a shell, with -I -B so nothing is written inside the
    // authorized module.
    Component {
        id: helperFactory

        Process {
            id: instance

            property int runId: 0
            readonly property string collected: collector.text

            stdout: StdioCollector {
                id: collector

                waitForEnd: true
                onStreamFinished: widget.run.outputFinished(instance.runId)
            }
            onExited: function (code, status) {
                widget.run.processExited(instance.runId, code, status);
            }
        }
    }

    Component.onCompleted: {
        Estado.subscribe(subscriber);
        Estado.setRunner(runner);
    }
    Component.onDestruction: {
        Estado.unsubscribe(subscriber);
        Estado.clearRunner(runner);
        widget.run.destroyed();
    }
}
