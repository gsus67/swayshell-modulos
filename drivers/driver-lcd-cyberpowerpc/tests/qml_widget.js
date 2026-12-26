// Test helper: stands in for the Quickshell/QtQuick runtime so the glue of Widget.qml runs in Node.js.
// It is prepended by test_module.py to the code that tests/js_harness.js evaluates, in the same context
// as the real Estado.js and Lanzador.js. Nothing is copied from Widget.qml: the property bindings, the
// effects handed to Lanzador.create, the Timer bindings, the Process handlers and the Component handlers
// are read from the real file and evaluated here against fakes, so an edit of the QML changes what the
// tests see. Needs the global WIDGET_QML (the text of Widget.qml).

// The QML expression or block that follows `anchor`: up to the end of the line where every bracket is closed.
function qmlExpression(source, anchor) {
    const match = anchor.exec(source);
    if (match === null)
        throw new Error("Widget.qml has nothing at " + anchor);
    const start = match.index + match[0].length;
    let depth = 0;
    let quote = "";
    let index = start;
    for (; index < source.length; index++) {
        const char = source.charAt(index);
        if (quote !== "") {
            if (char === "\\")
                index++;
            else if (char === quote)
                quote = "";
        } else if (char === "\"" || char === "'") {
            quote = char;
        } else if ("({[".indexOf(char) >= 0) {
            depth++;
        } else if (")}]".indexOf(char) >= 0) {
            depth--;
        } else if (char === "\n" && depth === 0) {
            break;
        }
    }
    return source.slice(start, index).trim();
}

// Runs QML code as QML does: names resolve against the item first (its properties), then the scope (ids, imports).
function qmlEvaluate(text, scope, item) {
    const names = Object.keys(scope).concat(["item"]);
    const values = Object.keys(scope).map(function (name) { return scope[name]; }).concat([item]);
    const body = text.charAt(0) === "{" ? text : "return (" + text + ");";
    return new Function(...names, "with (item) { " + body + " }")(...values);
}

function qmlBlock(source, start, end) {
    const from = source.search(start);
    const to = source.search(end);
    if (from < 0 || to < from)
        throw new Error("Widget.qml has no block " + start);
    return source.slice(from, to);
}

// The widget as the runtime would make it. fakes.Qt.resolvedUrl gives the folder URL, fakes.spawnNull makes
// the process factory give null (as createObject does when it cannot make the object), fakes.log collects
// what the processes were asked to do. Returns {widget, timer, processes, completed, destruction}.
function loadWidget(fakes) {
    const widget = {launched: false, watchdog: 0};
    const processes = [];
    const factoryText = qmlBlock(WIDGET_QML, /^\s*Component \{/m, /Component\.onCompleted:/);
    const timerText = qmlBlock(WIDGET_QML, /^\s*Timer \{/m, /^\s*Component \{/m);
    const scope = {widget: widget, Estado: Estado, Lanzador: Lanzador, Qt: fakes.Qt,
                   helperFactory: {createObject: createObject}};

    function createObject(parent, properties) {
        if (parent !== widget)
            throw new Error("the process must be a child of the widget");
        if (fakes.spawnNull)
            return null;
        const collector = {text: ""};
        const instance = {runId: properties.runId, command: properties.command};
        const own = Object.assign({}, scope, {instance: instance, collector: collector});
        let alive = false;
        Object.defineProperty(instance, "collected", {
            get: function () {
                return qmlEvaluate(qmlExpression(factoryText, /readonly property string collected:\s*/), own, instance);
            }
        });
        Object.defineProperty(instance, "running", {
            get: function () { return alive; },
            set: function (value) {
                alive = value;
                fakes.log.push("running:" + instance.runId + ":" + value);
            }
        });
        instance.signal = function (number) { fakes.log.push("signal:" + instance.runId + ":" + number); };
        instance.destroy = function () { fakes.log.push("destroy:" + instance.runId); };
        // What the runtime does: the collector says its stream ended, the process says how it ended.
        instance.output = function (text) {
            collector.text = text;
            qmlEvaluate(qmlExpression(factoryText, /onStreamFinished:\s*/), own, instance);
        };
        instance.exit = function (code, status) {
            qmlEvaluate(qmlExpression(factoryText, /onExited:\s*/), own, instance)(code, status);
        };
        processes.push(instance);
        return instance;
    }

    const property = function (name) {
        widget[name] = qmlEvaluate(qmlExpression(WIDGET_QML, new RegExp("property \\w+ " + name + ":\\s*")), scope, widget);
    };
    ["report", "errorCode", "moduleDirectory", "subscriber", "run", "runner"].forEach(property);

    const timer = {
        interval: function () { return qmlEvaluate(qmlExpression(timerText, /\binterval:\s*/), scope, widget); },
        repeat: function () { return qmlEvaluate(qmlExpression(timerText, /\brepeat:\s*/), scope, widget); },
        running: function () { return qmlEvaluate(qmlExpression(timerText, /\brunning:\s*/), scope, widget); },
        trigger: function () { return qmlEvaluate(qmlExpression(timerText, /\bonTriggered:\s*/), scope, widget); }
    };
    return {
        widget: widget,
        timer: timer,
        processes: processes,
        completed: function () { qmlEvaluate(qmlExpression(WIDGET_QML, /Component\.onCompleted:\s*/), scope, widget); },
        destruction: function () { qmlEvaluate(qmlExpression(WIDGET_QML, /Component\.onDestruction:\s*/), scope, widget); }
    };
}
