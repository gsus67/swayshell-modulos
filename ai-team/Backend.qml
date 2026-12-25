import QtQuick
import qs.core
import "Reply.js" as Reply

// Estado del panel y único puente con backend/ai_team.py. No se instancia al cargar el módulo
// (solo lo crea el panel al abrirse) y no tiene temporizadores: cada lectura la pide el usuario.
// La interpretación de las respuestas vive en Reply.js (lógica pura, con pruebas).
Item {
    id: backend

    property var agents: []
    property var roles: ({})
    property var usage: ({})
    property bool terminal: true
    property bool configInvalid: false
    property bool loaded: false
    property string error: ""
    property string notice: ""
    property var queue: []
    property var current: []
    // El backend acaba de guardar ese papel (y no queda otro guardado suyo en cola): solo su fila puede volver a
    // mostrar lo guardado. Actualizar, un set-role rechazado o que no arrancó, y los demás papeles no se señalan.
    signal roleSaved(string role)
    // Terminó una orden (con éxito o no, o no llegó a arrancar), con el estado ya actualizado: cada fila comprueba si
    // lo vigente de su papel sigue siendo del agente para el que se tecleó.
    signal commandEnded()
    readonly property bool usageLoading: Reply.usageLoading(runner.busy, current, queue)

    readonly property string script: decodeURIComponent(
        String(Qt.resolvedUrl("backend/ai_team.py")).replace(/^file:\/\//, ""))

    function reset(): void {
        error = "";
        notice = "";
    }

    // Al abrir el panel: estado de los agentes y, después, su uso.
    function refresh(): void {
        reset();
        usage = ({});
        send(["status"]);
        send(["usage"]);
    }

    function fail(code: string): void {
        error = code;
    }

    // ¿Hay un guardado de ese papel sin terminar, en marcha o en cola? (`current` solo es el que corre mientras el
    // ejecutor está ocupado: después solo recuerda el último.) Un guardado rechazado deja de contar al terminar.
    function saving(role: string): bool {
        return (runner.busy && current.length > 1 && current[0] === "set-role" && current[1] === role)
            || queue.some(args => args[0] === "set-role" && args[1] === role);
    }

    function setRole(role: string, agent: string, model: string, effort: string): void {
        reset();
        send(["set-role", role, agent, model, effort]);
    }

    function openAgent(agent: string, role: string): void {
        reset();
        send(role === "" ? ["launch", agent] : ["launch", agent, "--role", role]);
    }

    function send(args): void {
        queue = queue.concat([args]);
        next();
    }

    function next(): void {
        if (runner.busy || queue.length === 0)
            return;
        current = queue[0];
        queue = queue.slice(1);
        // -I: sin entorno ni directorio del script en sys.path; -B: no escribe __pycache__ en la copia.
        if (!runner.run(["-I", "-B", script].concat(current))) {
            // El ejecutor rechazó la orden: se avisa y se sigue con la cola en vez de perderla en silencio.
            fail("not-started");
            current = [];
            commandEnded();
            next();
        }
    }

    function finish(code: int, data: string): void {
        const outcome = Reply.interpret(current.length > 0 ? current[0] : "", code, data);
        if (outcome.error !== undefined) {
            fail(outcome.error);
        } else {
            if (outcome.agents !== undefined)
                agents = outcome.agents;
            if (outcome.roles !== undefined)
                roles = outcome.roles;
            if (outcome.usage !== undefined)
                usage = outcome.usage;
            if (outcome.terminal !== undefined)
                terminal = outcome.terminal;
            if (outcome.configInvalid !== undefined)
                configInvalid = outcome.configInvalid;
            if (outcome.loaded !== undefined)
                loaded = outcome.loaded;
            if (outcome.notice !== undefined)
                notice = outcome.notice;
            // Si ese mismo papel tiene otro guardado en cola, se avisa solo en el último: el campo no salta a un
            // valor intermedio ni pierde lo tecleado entre uno y otro (si el último se rechaza, queda lo tecleado).
            if (outcome.roles !== undefined && outcome.notice === "saved" && current.length > 1
                    && current[0] === "set-role"
                    && !queue.some(args => args[0] === "set-role" && args[1] === current[1]))
                roleSaved(current[1]);
        }
        commandEnded();
        next();
    }

    LocalRunner {
        id: runner
        executable: "/usr/bin/python3"
        declared: true
        timeoutMs: 30000
        onFinished: (code, data) => backend.finish(code, data)
    }
}
