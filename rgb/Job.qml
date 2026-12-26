import QtQuick
import Quickshell
import Quickshell.Io
import "Strings.js" as Strings

// Un único proceso hijo acotado: python3 -I -B rgb_cli.py <orden>. Se mata al
// destruirse el componente. El plazo (timeoutMs) arranca justo antes de lanzar
// el hijo y se para al terminar. Si el lanzamiento falla (`running` vuelve a
// ser falso sin que haya habido `started` ni `exited`), la orden acaba al
// instante con «start_failed», no con «timeout»; el plazo solo vence si el hijo
// sí arrancó y no contesta (no queda ocupado para siempre). Si el proceso termina
// sin escribir nada, el error es «no_response» cuando salió con un código real,
// «killed» cuando lo mató una señal (falta de memoria, SIGSEGV o un kill
// ajeno: sí arrancó, y esa salida manda aunque haya escrito algo a medias) y
// «start_failed» solo si no llegó a haber proceso (`Strings.silentFailure`).
// La orden de línea de órdenes responde siempre en JSON, también ante
// argumentos malos (`bad_request`).
Scope {
    id: job

    property string script: ""
    property int timeoutMs: 20000
    property int maxOutputBytes: 262144
    readonly property bool busy: process.running || deadline.running
    // Objeto JSON de la orden, o {ok: false, error: <código>}.
    signal finished(var result)

    property string _output: ""
    property string _error: ""
    property int _remaining: 0
    property bool _started: false

    function start(args: var): bool {
        if (busy || script === "")
            return false;
        _output = "";
        _error = "";
        _started = false;
        _remaining = Math.max(1, Math.min(maxOutputBytes, 1048576));
        deadline.restart();
        process.command = ["/usr/bin/python3", "-I", "-B", script].concat(args);
        process.running = true;
        return true;
    }

    function abort(code: string): void {
        _error = code;
        _output = "";
        if (process.running)
            process.signal(9);
        else
            complete(-1, false);
    }

    function collect(chunk: string): void {
        if (_error !== "")
            return;
        // SplitParser decodifica UTF-8: se cobran cuatro bytes por unidad como cota.
        _remaining -= 4 * chunk.length;
        if (_remaining < 0)
            abort("parse");
        else
            _output += chunk;
    }

    // `code`: código de salida real (>= 0) o -1 si no hubo proceso; `killed`: lo
    // mató una señal (en ese caso `code` no es un código de salida).
    function complete(code: int, killed: bool): void {
        deadline.stop();
        // Sin salida: con un código de salida real el proceso sí arrancó y
        // terminó sin contestar (`no_response`); si lo mató una señal, también
        // arrancó (`killed`); solo sin proceso es `start_failed`. Un proceso
        // muerto por señal no deja un resultado fiable: su salida a medias no se lee.
        let result = {ok: false, error: _error !== "" ? _error : Strings.silentFailure(code, killed)};
        if (_error === "" && !killed && _output.trim() !== "") {
            try {
                const parsed = JSON.parse(_output.trim());
                result = parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)
                    ? parsed : {ok: false, error: "parse"};
            } catch (error) {
                result = {ok: false, error: "parse"};
            }
        }
        finished(result);
    }

    Component.onDestruction: {
        if (process.running)
            process.signal(9);
    }

    Timer {
        id: deadline
        interval: Math.max(1, Math.min(job.timeoutMs, 60000))
        onTriggered: job.abort("timeout")
    }

    Process {
        id: process

        stdout: SplitParser {
            splitMarker: ""
            onRead: data => job.collect(data)
        }

        onStarted: job._started = true
        // Sin python3 o sin permiso para lanzarlo no hay `exited`: solo `running` pasa a falso.
        onRunningChanged: if (!running && !job._started)
            job.complete(-1, false)
        onExited: (exitCode, exitStatus) => job.complete(exitCode, exitStatus !== 0)
    }
}
