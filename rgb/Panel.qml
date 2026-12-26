pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import Quickshell.Io
import qs.core
import "Strings.js" as Strings

// El trabajo empieza al instanciarse este panel (el manejador de carga lanza la
// primera consulta) y se detiene al destruirse; si la parada no llega, el
// servidor de OpenRGB (en su entorno aislado) se para al vencer la inactividad (120 s).
// Al reabrir el panel justo después de cerrarlo, el supervisor nuevo espera al
// anterior (cerrojo, `LOCK_WAIT_SECONDS` en server.py) en vez de fallar con «busy».
Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    signal closeRequested()

    readonly property string language: I18n.selectedLanguage
    readonly property string script: decodeURIComponent(
        Qt.resolvedUrl("rgb_cli.py").toString().replace(/^file:\/\//, ""))
    readonly property string webHub: "https://webhub.corsair.com/"

    // loading | starting | ready | stopped | idle (nada habilitado o faltan paquetes)
    property string phase: "loading"
    property var inventory: ({requirements: {bwrap: true, openrgb: true, setpriv: true},
        corsair: {present: false, rule: false}, devices: []})
    property var controllers: []
    property string selectedId: ""
    property string errorCode: ""
    property string serverError: ""
    property string notice: ""
    property bool restartWanted: false
    property var queue: []
    property var current: null

    property string draftMode: ""
    property string draftColor: "#ffffff"
    property int draftBrightness: 100
    property int draftSpeed: 50
    property bool draftRandom: false

    readonly property var selected: controllers.find(item => item.id === selectedId) ?? null
    readonly property var selectedMode: selected === null ? null
        : (selected.modes.find(item => item.name === draftMode) ?? null)
    readonly property var missing: {
        const list = [];
        if (!inventory.requirements.openrgb)
            list.push("openrgb");
        if (!inventory.requirements.bwrap)
            list.push("bubblewrap");
        if (!inventory.requirements.setpriv)
            list.push("util-linux");
        return list;
    }
    readonly property int usable: inventory.devices.filter(item => item.enabled && item.unique).length
    readonly property bool working: cli.busy || queue.length > 0

    implicitWidth: Math.round(Theme.fieldWidth * 1.9) + 2 * Theme.spacing
    implicitHeight: Math.min(Theme.scaled(560), column.implicitHeight + 2 * Theme.spacing)

    function tr(key: string, args: var): string {
        return Strings.t(language, key, args);
    }

    function enqueue(item: var): void {
        // Solo importa la última escritura pendiente de cada aparato.
        if (item.kind === "set")
            queue = queue.filter(entry => entry.kind !== "set" || entry.id !== item.id);
        queue = queue.concat([item]);
        pump();
    }

    function pump(): void {
        if (cli.busy || queue.length === 0)
            return;
        current = queue[0];
        queue = queue.slice(1);
        if (!cli.start(current.args)) {
            current = null;
            errorCode = "start_failed";
        }
    }

    function refresh(restart: bool): void {
        notice = "";
        errorCode = "";
        enqueue({kind: "devices", args: ["devices"], restart: restart});
    }

    function toggleDevice(id: string, on: bool): void {
        enqueue({kind: on ? "enable" : "disable", args: [on ? "enable" : "disable", id]});
    }

    function startServer(): void {
        if (server.running)
            return;
        serverError = "";
        phase = "starting";
        // setpriv activa PDEATHSIG antes de que arranque el intérprete (se conserva
        // en el exec): si muere el hilo que lanzó el proceso, el supervisor recibe
        // SIGTERM aunque aún no haya llegado a su primera línea. No cubre el
        // instante entre el fork y el prctl de setpriv (ver el README).
        server.command = ["/usr/bin/setpriv", "--pdeathsig", "TERM", "--",
                          "/usr/bin/python3", "-I", "-B", script, "serve"];
        server.running = true;
    }

    // Los nodos permitidos al entorno se fijan al arrancar: cambiar algo exige reiniciar.
    function restartServer(): void {
        controllers = [];
        if (server.running) {
            restartWanted = true;
            server.signal(15);
        } else {
            settle();
        }
    }

    function settle(): void {
        if (missing.length > 0 || usable === 0) {
            phase = "idle";
        } else {
            startServer();
        }
    }

    function serverLine(line: string): void {
        let value = null;
        try {
            value = JSON.parse(line);
        } catch (error) {
            return;
        }
        if (value === null || typeof value !== "object")
            return;
        if (value.ready === true) {
            phase = "ready";
            enqueue({kind: "list", args: ["list"]});
        } else if (value.ok === false && typeof value.error === "string") {
            serverError = value.error;
        }
    }

    function serverExited(): void {
        controllers = [];
        queue = queue.filter(item => item.kind !== "list" && item.kind !== "set");
        if (restartWanted) {
            restartWanted = false;
            settle();
        } else if (serverError === "no_devices") {
            phase = "idle";
        } else {
            phase = "stopped";
            errorCode = serverError;
        }
    }

    function loadDraft(): void {
        if (selected === null)
            return;
        const state = selected.state;
        const names = selected.modes.map(item => item.name);
        const wanted = state !== null && names.indexOf(state.mode) >= 0 ? state.mode
            : (names.indexOf("Static") >= 0 ? "Static" : (names.length > 0 ? names[0] : ""));
        draftMode = wanted;
        draftColor = state !== null && /^#[0-9a-f]{6}$/.test(state.color) ? state.color : "#ffffff";
        draftBrightness = state !== null ? state.brightness : 100;
        draftSpeed = state !== null && state.speed !== null ? state.speed : 50;
        draftRandom = state !== null && state.random === true;
    }

    function sendDraft(): void {
        const mode = selectedMode;
        if (selected === null || !selected.writable || mode === null)
            return;
        const args = ["set", selected.id, "--mode=" + mode.name];
        if (mode.color === "single")
            args.push("--color=" + draftColor);
        if (mode.brightness || mode.color === "single")
            args.push("--brightness=" + draftBrightness);
        if (mode.speed)
            args.push("--speed=" + draftSpeed);
        if (mode.random)
            args.push("--random=" + (draftRandom ? 1 : 0));
        notice = "";
        errorCode = "";
        enqueue({kind: "set", id: selected.id, args: args});
    }

    function handle(result: var): void {
        const item = current;
        current = null;
        if (item === null) {
            pump();
            return;
        }
        if (result.ok !== true) {
            if (item.kind === "list" && result.error === "server_stopped")
                phase = "stopped";
            else
                errorCode = typeof result.error === "string" ? result.error : "generic";
        } else if (item.kind === "devices" || item.kind === "enable" || item.kind === "disable") {
            inventory = result;
            if (item.kind !== "devices" || item.restart === true)
                restartServer();
        } else if (item.kind === "list") {
            controllers = result.devices;
            if (controllers.find(entry => entry.id === selectedId) === undefined) {
                const first = controllers.find(entry => entry.writable) ?? controllers[0];
                selectedId = first === undefined ? "" : first.id;
            }
            loadDraft();
        } else if (item.kind === "set") {
            controllers = controllers.map(entry => entry.id === result.device.id ? result.device : entry);
            notice = tr("panel.applied");
        }
        pump();
    }

    onSelectedIdChanged: loadDraft()
    Component.onCompleted: refresh(true)
    Component.onDestruction: {
        queue = [];
        restartWanted = false;
        if (server.running)
            server.signal(15);
        server.running = false;
    }

    Job {
        id: cli
        script: panel.script
        onFinished: result => panel.handle(result)
    }

    Process {
        id: server
        stdout: SplitParser {
            onRead: line => panel.serverLine(line)
        }
        onExited: (code, status) => panel.serverExited()
    }

    // Todo texto del panel se pinta como texto plano: parte de él (nombres de
    // aparatos) viene de terceros y un nombre con marcado no debe interpretarse.
    component Note: Text {
        textFormat: Text.PlainText
        width: parent ? parent.width : implicitWidth
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        wrapMode: Text.WordWrap
    }

    component Heading: Text {
        textFormat: Text.PlainText
        width: parent ? parent.width : implicitWidth
        color: Theme.text
        font.family: Theme.fontFamily
        font.pixelSize: Theme.bodyFontSize
        font.bold: true
        wrapMode: Text.WordWrap
        Accessible.role: Accessible.Heading
    }

    Flickable {
        id: flick
        anchors.fill: parent
        anchors.margins: Theme.spacing
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {}

        Column {
            id: column
            width: flick.width - Theme.spacing
            spacing: Theme.spacing

            Heading { text: panel.tr("panel.title") }

            Text {
                textFormat: Text.PlainText
                width: parent.width
                visible: text !== ""
                text: panel.errorCode !== "" ? Strings.errorText(panel.language, panel.errorCode) : ""
                color: Theme.statusBad
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                wrapMode: Text.WordWrap
                Accessible.role: Accessible.AlertMessage
            }

            Note {
                visible: panel.missing.length > 0
                text: panel.tr("panel.requirements", {packages: panel.missing.join(", ")})
                color: Theme.warning
            }

            Note {
                visible: panel.phase === "loading" || panel.phase === "starting"
                text: panel.tr("panel.starting")
            }

            Row {
                width: parent.width
                spacing: Theme.spacing
                visible: panel.phase === "stopped"

                Note {
                    width: parent.width - restart.width - Theme.spacing
                    text: panel.tr("panel.stopped")
                    anchors.verticalCenter: parent.verticalCenter
                }
                Chip {
                    id: restart
                    text: panel.tr("panel.restart")
                    onClicked: panel.refresh(true)
                }
            }

            Heading { text: panel.tr("panel.devices") }

            Note {
                visible: panel.inventory.devices.length === 0 && panel.phase !== "loading"
                text: panel.tr("panel.noDevices") + " " + panel.tr("panel.noDevicesHint")
            }

            Repeater {
                model: panel.inventory.devices

                Toggle {
                    id: row
                    required property var modelData
                    width: column.width
                    enabled: row.modelData.unique
                    text: row.modelData.name + " (" + row.modelData.usb + ")"
                        + (row.modelData.unique ? ""
                            : " — " + Strings.reasonText(panel.language, "not_unique"))
                    checked: row.modelData.enabled
                    Accessible.name: panel.tr("panel.enableDevice", {name: row.modelData.name})
                    onToggled: panel.toggleDevice(row.modelData.id, row.checked)
                }
            }

            Row {
                spacing: Theme.spacing
                Chip {
                    text: panel.tr("panel.enableAll")
                    enabled: panel.inventory.devices.length > 0
                    onClicked: panel.toggleDevice("all", true)
                }
                Chip {
                    text: panel.tr("panel.disableAll")
                    enabled: panel.inventory.devices.length > 0
                    onClicked: panel.toggleDevice("all", false)
                }
                Chip {
                    text: panel.tr("panel.rescan")
                    onClicked: panel.refresh(true)
                }
            }

            Note {
                visible: panel.phase === "idle" && panel.missing.length === 0
                    && panel.inventory.devices.length > 0
                text: panel.tr("panel.noneEnabled")
            }

            Note { text: panel.tr("panel.lcdNote") }

            // Aparato elegido y sus ajustes.
            Column {
                width: parent.width
                spacing: Theme.spacing
                visible: panel.phase === "ready" && panel.controllers.length > 0

                Heading { text: panel.tr("panel.selected") }

                Flow {
                    width: parent.width
                    spacing: Math.round(Theme.spacing / 2)
                    visible: panel.controllers.length > 1

                    Repeater {
                        model: panel.controllers

                        Chip {
                            id: pick
                            required property var modelData
                            text: pick.modelData.name
                            accented: pick.modelData.id === panel.selectedId
                            onClicked: panel.selectedId = pick.modelData.id
                        }
                    }
                }

                Note {
                    visible: panel.selected !== null && !panel.selected.writable
                    text: panel.selected === null ? ""
                        : (Strings.reasonText(panel.language, panel.selected.reason) || panel.tr("panel.readOnly"))
                }

                Column {
                    width: parent.width
                    spacing: Theme.spacing
                    visible: panel.selected !== null && panel.selected.writable

                    Heading { text: panel.tr("panel.mode") }

                    Flow {
                        width: parent.width
                        spacing: Math.round(Theme.spacing / 2)

                        Repeater {
                            model: panel.selected === null ? [] : panel.selected.modes

                            Chip {
                                id: modeChip
                                required property var modelData
                                text: modeChip.modelData.name
                                accented: modeChip.modelData.name === panel.draftMode
                                onClicked: {
                                    panel.draftMode = modeChip.modelData.name;
                                    panel.sendDraft();
                                }
                            }
                        }
                    }

                    Column {
                        width: parent.width
                        spacing: Theme.spacing
                        visible: panel.selectedMode !== null && panel.selectedMode.color === "single"

                        Heading { text: panel.tr("panel.color") }

                        Note {
                            visible: panel.selected !== null && panel.selected.state === null
                            text: panel.tr("panel.noColorState")
                        }

                        ColorPicker {
                            width: parent.width
                            language: panel.language
                            color: panel.draftColor
                            onCommitted: value => {
                                panel.draftColor = value;
                                panel.sendDraft();
                            }
                        }
                    }

                    Column {
                        width: parent.width
                        spacing: Math.round(Theme.spacing / 2)
                        visible: panel.selectedMode !== null
                            && (panel.selectedMode.brightness || panel.selectedMode.color === "single")

                        Heading {
                            text: panel.selectedMode !== null && panel.selectedMode.brightness
                                ? panel.tr("panel.brightness") : panel.tr("panel.brightnessEmulated")
                        }
                        GradientSlider {
                            width: parent.width
                            from: 0
                            to: 100
                            stepSize: 1
                            value: panel.draftBrightness
                            label: panel.tr("panel.brightness")
                            onMoved: panel.draftBrightness = Math.round(value)
                            onCommitted: panel.sendDraft()
                        }
                    }

                    Column {
                        width: parent.width
                        spacing: Math.round(Theme.spacing / 2)
                        visible: panel.selectedMode !== null && panel.selectedMode.speed

                        Heading { text: panel.tr("panel.speed") }
                        GradientSlider {
                            width: parent.width
                            from: 0
                            to: 100
                            stepSize: 1
                            value: panel.draftSpeed
                            label: panel.tr("panel.speed")
                            onMoved: panel.draftSpeed = Math.round(value)
                            onCommitted: panel.sendDraft()
                        }
                    }

                    Toggle {
                        width: parent.width
                        visible: panel.selectedMode !== null && panel.selectedMode.random
                        text: panel.tr("panel.random")
                        checked: panel.draftRandom
                        onToggled: {
                            panel.draftRandom = checked;
                            panel.sendDraft();
                        }
                    }
                }

                Note {
                    visible: panel.working || panel.notice !== ""
                    text: panel.working ? panel.tr("panel.applying") : panel.notice
                }
            }

            Note { text: panel.tr("panel.idleNote") }

            // Teclado Corsair: se gestiona con su Web Hub; nada se abre hasta pulsar el botón.
            Heading { text: panel.tr("panel.corsair.title") }

            Note { text: panel.tr("panel.corsair.hint") }

            Note {
                text: panel.inventory.corsair.present ? panel.tr("panel.corsair.present")
                    : panel.tr("panel.corsair.absent")
            }

            Note {
                text: panel.inventory.corsair.rule ? panel.tr("panel.corsair.rule")
                    : panel.tr("panel.corsair.noRule")
                color: panel.inventory.corsair.rule ? Theme.statusGood : Theme.warning
            }

            Chip {
                text: panel.tr("panel.corsair.open")
                onClicked: Qt.openUrlExternally(panel.webHub)
            }
        }
    }
}
