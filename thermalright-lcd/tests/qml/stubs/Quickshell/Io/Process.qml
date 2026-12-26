import QtQuick

// Sustituto de Quickshell.Io.Process: no lanza nada; anota la orden y termina
// enseguida con una salida JSON mínima.
Item {
    id: stub
    property var command: []
    property var environment
    property var stdout
    property bool running: false
    signal exited(int exitCode, int exitStatus)

    Component.onCompleted: Probe.processes = Probe.processes + 1

    onRunningChanged: {
        if (running) {
            Probe.started = Probe.started.concat([command.join(" ")]);
            finish.restart();
        }
    }

    Timer {
        id: finish
        interval: 1
        onTriggered: {
            stub.running = false;
            if (stub.stdout) {
                stub.stdout.text = Probe.reply;
                stub.stdout.streamFinished();
            }
            stub.exited(0, 0);
        }
    }
}
