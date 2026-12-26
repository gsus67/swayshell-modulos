import QtQuick
import Quickshell.Io

// Ejecuta las órdenes del módulo una a una (`/usr/bin/python3 -I -B bin/thermalright_lcd.py ...`).
// Solo actúa cuando el panel se lo pide; no hay nada en marcha mientras está cerrado.
Item {
    id: runner
    required property string moduleDir
    property string language: "es"
    property bool busy: current !== null
    property var queue: []
    property var current: null
    property bool exited: false
    property bool streamDone: false
    property string output: ""
    signal finished(string tag, var result)

    function run(tag, args) {
        // Las lecturas repetidas no se acumulan: basta una pendiente por etiqueta.
        if (tag.startsWith("poll:") && (queue.some(item => item.tag === tag) || (current !== null && current.tag === tag)))
            return;
        queue = queue.concat([{ tag: tag, args: args }]);
        next();
    }

    function next() {
        if (current !== null || queue.length === 0)
            return;
        current = queue[0];
        queue = queue.slice(1);
        exited = false;
        streamDone = false;
        output = "";
        process.command = ["/usr/bin/python3", "-I", "-B",runner.moduleDir + "/bin/thermalright_lcd.py"].concat(current.args);
        process.running = true;
    }

    // Se entrega cuando el proceso ha terminado y su salida está completa.
    function settle() {
        if (!exited)
            return;
        if (streamDone)
            deliver();
        else
            late.restart();
    }

    function deliver() {
        if (current === null)
            return;
        late.stop();
        const entry = current;
        current = null;
        let result = { ok: false, message: "" };
        try {
            const parsed = JSON.parse(output);
            if (parsed !== null && typeof parsed === "object")
                result = parsed;
        } catch (error) {
            result = { ok: false, message: "" };
        }
        runner.finished(entry.tag, result);
        next();
    }

    Process {
        id: process
        environment: ({ "LC_ALL": runner.language === "en" ? "en_US.UTF-8" : "es_ES.UTF-8" })
        stdout: StdioCollector {
            onStreamFinished: {
                runner.output = text;
                runner.streamDone = true;
                runner.settle();
            }
        }
        onExited: {
            runner.exited = true;
            runner.settle();
        }
    }

    // Si la salida no llega a cerrarse tras terminar el proceso, se da por fallido.
    Timer {
        id: late
        interval: 1500
        onTriggered: runner.deliver()
    }
}
