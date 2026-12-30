import QtQuick
import qs.core
import "../core/ui/Reply.js" as Reply

Item {
    id: backend

    property var agents: []
    property var roles: ({})
    property var usage: ({})
    property bool terminal: true
    property string terminalName: ""
    property bool configInvalid: false
    property bool loaded: false
    property string error: ""
    property string notice: ""
    property var queue: []
    property var current: []
    property var warnings: []
    signal roleSaved(string role)
    signal rolesReplaced()
    signal commandEnded()
    readonly property bool usageLoading: Reply.usageLoading(runner.busy, current, queue)
    readonly property bool recommending: Reply.pending("recommend", runner.busy, current, queue)
    readonly property bool switchingSecond: Reply.pending("second-coder", runner.busy, current, queue)

    readonly property string script: decodeURIComponent(
        String(Qt.resolvedUrl("ai_team.py")).replace(/^file:[/][/]/, ""))

    function reset(): void {
        error = "";
        notice = "";
    }

    function refresh(): void {
        reset();
        usage = ({});
        send(["status"]);
        send(["usage"]);
    }

    function fail(code: string): void {
        error = code;
    }

    function saving(role: string): bool {
        return (runner.busy && current.length > 1 && current[0] === "set-role" && current[1] === role)
            || queue.some(args => args[0] === "set-role" && args[1] === role);
    }

    function setRole(role: string, agent: string, model: string, effort: string): void {
        reset();
        send(["set-role", role, agent, model, effort]);
    }

    function recommend(): void {
        reset();
        send(["recommend"]);
    }

    function setSecondCoder(enabled: bool): void {
        reset();
        send(["second-coder", enabled ? "on" : "off"]);
    }

    function openAgent(agent: string, role: string): void {
        reset();
        send(role === "" ? ["launch", agent] : ["launch", agent, "--role", role]);
    }

    function dropLaunch(args): void {
        if (args[0] === "set-role")
            queue = queue.filter(other => other[0] !== "launch" || other[3] !== args[1]);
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
        if (!runner.run(["-I", "-B", script].concat(current))) {
            fail("not-started");
            dropLaunch(current);
            current = [];
            commandEnded();
            next();
        }
    }

    function finish(code: int, data: string): void {
        const outcome = Reply.interpret(current.length > 0 ? current[0] : "", code, data);
        if (outcome.error !== undefined) {
            fail(outcome.error);
            dropLaunch(current);
        } else {
            if (outcome.agents !== undefined)
                agents = outcome.agents;
            if (outcome.roles !== undefined)
                roles = outcome.roles;
            if (outcome.usage !== undefined)
                usage = outcome.usage;
            if (outcome.terminal !== undefined)
                terminal = outcome.terminal;
            if (outcome.terminalName !== undefined)
                terminalName = outcome.terminalName;
            if (outcome.configInvalid !== undefined)
                configInvalid = outcome.configInvalid;
            if (outcome.loaded !== undefined)
                loaded = outcome.loaded;
            if (outcome.warnings !== undefined)
                warnings = outcome.warnings;
            if (outcome.notice !== undefined)
                notice = outcome.notice;
            if (outcome.roles !== undefined && current.length > 0 && current[0] === "recommend")
                rolesReplaced();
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
