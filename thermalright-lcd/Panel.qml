pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs
import QtQuick.Layouts
import Quickshell.Io
import qs.core

// Panel del módulo: se crea al abrirse. Mientras está abierto lee el estado cada
// 2 s; al cerrarse no queda nada en marcha (el motor es un servicio aparte).
Item {
    id: panel
    required property var settings
    required property var screen
    required property var services
    signal closeRequested()

    implicitWidth: Theme.scaled(760)
    implicitHeight: Theme.scaled(600)

    readonly property string moduleDir: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, "")).replace(/\/$/, "")
    readonly property bool english: I18n.selectedLanguage === "en"
    // Textos en inglés del módulo (el castellano es el texto original de cada clave).
    readonly property var catalog: {
        try {
            return JSON.parse(catalogFile.text()).en ?? ({});
        } catch (error) {
            return ({});
        }
    }
    property int tab: 0
    property var st: ({})
    property var sys: ({})
    property string notice: ""
    property bool noticeBad: false
    property bool paletteSent: false
    property bool alive: false
    // El anfitrión del panel lo lee: con un diálogo de archivos abierto no cubre la
    // pantalla con su capa (que tiene el teclado en exclusiva) ni cierra el panel.
    readonly property bool fileDialogOpen: themeDialog.visible || pictureDialog.visible
    // Brillo enviado y aún sin confirmar por la siguiente lectura del motor: el
    // control no vuelve al valor antiguo mientras tanto.
    property bool brightnessHold: false
    property bool brightnessDone: false
    readonly property var metrics: st.metrics ?? ({})
    // Ajustes del motor (no se llama «state» para no tapar la propiedad state de Item).
    readonly property var engineState: st.state ?? ({})
    readonly property var tabs: [tr("Inicio"), tr("Pantalla"), tr("Temas"), tr("Visuales"), tr("Consumo"), tr("Sistema")]

    function tr(source, a, b, c) {
        let text = english ? (catalog[source] ?? source) : source;
        const values = [a, b, c];
        for (let i = 0; i < 3; ++i)
            text = text.replace("%" + (i + 1), values[i] === undefined ? "" : String(values[i]));
        return text;
    }

    function hex(color) {
        const part = value => ("0" + Math.round(value * 255).toString(16)).slice(-2);
        return "#" + part(color.r) + part(color.g) + part(color.b);
    }

    function send(command, args) {
        runner.run("cmd:" + command, ["cmd", command].concat(args ?? []));
    }

    function poll() {
        runner.run("poll:status", ["cmd", "status"]);
    }

    function pushPalette() {
        const data = {
            name: Theme.themeName, font: Theme.fontFamily, background: hex(Theme.base), foreground: hex(Theme.text),
            accent: hex(Theme.accent), muted: hex(Theme.muted), green: hex(Theme.statusGood)
        };
        runner.run("palette", ["cmd", "palette", JSON.stringify(data)]);
    }

    function systemRefresh() {
        runner.run("system", ["system"]);
    }

    function pathOf(url) {
        return decodeURIComponent(url.toString().replace(/^file:\/\//, ""));
    }

    function show(result) {
        notice = result.message ?? "";
        noticeBad = result.ok === false;
    }

    function number(value, unit, digits) {
        return value === undefined || value === null || value < 0 ? "—" : Number(value).toFixed(digits ?? 0) + " " + unit;
    }

    function reasonText(reason) {
        return reason ? tr(reason) : "";
    }

    function yes(value) {
        return value ? tr("Sí") : tr("No");
    }

    // El panel solo existe abierto: al crearse empieza a leer y al destruirse lo
    // deja todo parado (el sondeo y el envío de brillo dependen de `alive`).
    Component.onCompleted: {
        alive = true;
        poll();
        systemRefresh();
    }
    Component.onDestruction: alive = false

    FileView {
        id: catalogFile
        path: panel.moduleDir + "/i18n/messages.json"
        blockLoading: true
    }

    TrRunner {
        id: runner
        moduleDir: panel.moduleDir
        language: panel.english ? "en" : "es"
        onFinished: (tag, result) => {
            if (tag === "poll:status") {
                panel.st = result;
                if (panel.brightnessHold && panel.brightnessDone)
                    panel.brightnessHold = false;
                if (result.ok === true && !panel.paletteSent) {
                    panel.paletteSent = true;
                    panel.pushPalette();
                }
            } else if (tag === "system") {
                panel.sys = result;
            } else {
                if (tag === "cmd:brightness")
                    panel.brightnessDone = true;
                panel.show(result);
                if (tag === "build" || tag.startsWith("service-"))
                    panel.systemRefresh();
                if (tag !== "palette")
                    panel.poll();
            }
        }
    }

    // Solo existe con el panel abierto.
    Timer {
        interval: 2000
        running: panel.alive
        repeat: true
        onTriggered: panel.poll()
    }

    FileDialog {
        id: themeDialog
        title: panel.tr("Importar tema")
        nameFilters: [panel.tr("Temas (*.json *.png *.jpg *.jpeg *.webp)")]
        onAccepted: panel.send("import-theme", [panel.pathOf(selectedFile)])
    }

    FileDialog {
        id: pictureDialog
        title: panel.tr("Elegir imagen")
        nameFilters: [panel.tr("Imágenes (*.png *.jpg *.jpeg *.webp *.svg)")]
        onAccepted: panel.send("picture", [panel.pathOf(selectedFile)])
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.spacing

        Flow {
            Layout.fillWidth: true
            spacing: Theme.spacing
            Repeater {
                model: panel.tabs
                TrButton {
                    required property int index
                    required property string modelData
                    label: modelData
                    active: panel.tab === index
                    onClicked: {
                        panel.tab = index;
                        if (index === 5)
                            panel.systemRefresh();
                    }
                }
            }
        }

        TrText {
            Layout.fillWidth: true
            visible: panel.notice !== ""
            text: panel.notice
            color: panel.noticeBad ? Theme.critical : Theme.statusGood
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: panel.tab

            // Inicio
            TrPage {
                Image {
                    id: live
                    Layout.preferredWidth: Theme.scaled(480)
                    Layout.preferredHeight: Theme.scaled(180)
                    fillMode: Image.PreserveAspectFit
                    cache: false
                    asynchronous: true
                    source: panel.st.livePreview ? panel.st.livePreview + "#" + panel.st.previewRevision : ""
                }
                TrRow {
                    label: panel.tr("Pantalla")
                    value: panel.st.device ? panel.st.device + " (" + panel.st.resolution + ")" : "—"
                }
                TrRow {
                    label: panel.tr("Conexión USB")
                    value: panel.st.ok === true ? (panel.st.usbPresent ? panel.tr("Conectada") : panel.tr("Sin conexión")) : panel.tr("Motor detenido")
                }
                TrText {
                    Layout.fillWidth: true
                    visible: !!panel.st.deviceError
                    text: panel.st.deviceError ?? ""
                    color: Theme.critical
                }
                TrText {
                    Layout.fillWidth: true
                    visible: panel.st.ok === false && !!panel.st.message
                    text: panel.st.message ?? ""
                    color: Theme.statusWarn
                }
                TrRow {
                    label: panel.tr("Tema actual")
                    value: panel.engineState.current_theme ?? "—"
                }
                TrRow {
                    label: panel.tr("Fotogramas por segundo")
                    value: panel.st.fpsNow === undefined ? "—" : String(panel.st.fpsNow) + (panel.st.autoReason ? " (" + panel.reasonText(panel.st.autoReason) + ")" : "")
                }
                TrRow {
                    label: panel.tr("Dibujo / envío")
                    value: panel.st.drawMs === undefined ? "—" : panel.st.drawMs + " ms / " + panel.st.sendMs + " ms"
                }
                TrRow {
                    label: panel.tr("Fotogramas enviados")
                    value: panel.st.framesSent === undefined ? "—" : String(panel.st.framesSent)
                }
                TrText {
                    Layout.fillWidth: true
                    visible: !!panel.st.audioError
                    text: panel.st.audioError ?? ""
                    color: Theme.statusWarn
                }
                TrButton {
                    label: panel.tr("Reconectar la pantalla")
                    onClicked: runner.run("cmd:reconnect", ["reconnect"])
                }
            }

            // Pantalla
            TrPage {
                TrText { text: panel.tr("Brillo") + ": " + Math.round(brightness.value) + " %"; Layout.fillWidth: true }
                Slider {
                    id: brightness
                    Layout.fillWidth: true
                    from: 0
                    to: 100
                    stepSize: 1
                    // Arrastre: se envía al soltar. Teclado o rueda: se envía tras una
                    // breve pausa para no mandar una orden por cada paso.
                    onMoved: if (!pressed) brightnessSend.restart()
                    onPressedChanged: if (!pressed) brightnessSend.restart()
                }
                // El valor sigue al del motor salvo mientras se arrastra o hay un envío
                // pendiente; Binding mantiene el enlace aunque el usuario mueva el control.
                Binding {
                    target: brightness
                    property: "value"
                    value: panel.engineState.brightness ?? 50
                    when: !brightness.pressed && !brightnessSend.running && !panel.brightnessHold
                }
                Timer {
                    id: brightnessSend
                    interval: 250
                    repeat: false
                    onTriggered: {
                        panel.brightnessHold = true;
                        panel.brightnessDone = false;
                        panel.send("brightness", [String(Math.round(brightness.value))]);
                    }
                }
                TrText { text: panel.tr("Giro"); color: Theme.muted }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    Repeater {
                        model: [0, 90, 180, 270]
                        TrButton {
                            required property int modelData
                            label: modelData + "°"
                            active: panel.engineState.orientation === modelData
                            onClicked: panel.send("orientation", [String(modelData)])
                        }
                    }
                }
                TrText { text: panel.tr("Fotogramas por segundo"); color: Theme.muted }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    Repeater {
                        model: ["auto", "4", "8", "15", "30"]
                        TrButton {
                            required property string modelData
                            label: modelData === "auto" ? panel.tr("Automático") : modelData
                            active: modelData === "auto" ? panel.engineState.fps === 0 : String(panel.engineState.fps) === modelData
                            onClicked: panel.send("fps", [modelData])
                        }
                    }
                }
                TrText { text: panel.tr("Reloj"); color: Theme.muted }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    Repeater {
                        model: ["24h", "12h"]
                        TrButton {
                            required property string modelData
                            label: modelData
                            active: panel.engineState.clock === modelData
                            onClicked: panel.send("clock", [modelData])
                        }
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    TrButton {
                        label: panel.tr("Superposición de métricas")
                        active: panel.engineState.overlay_enabled === true
                        onClicked: panel.send("overlay", [panel.engineState.overlay_enabled === true ? "off" : "on"])
                    }
                    TrButton {
                        label: panel.tr("Modo juego (oculta el visualizador con la CPU alta)")
                        active: panel.engineState.game_enabled === true
                        onClicked: panel.send("game", [panel.engineState.game_enabled === true ? "off" : "on"])
                    }
                }
            }

            // Temas
            TrPage {
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    TrButton {
                        label: panel.tr("Importar tema")
                        onClicked: themeDialog.open()
                    }
                    TrButton {
                        label: panel.tr("Imagen en bloques (Picture FX)")
                        onClicked: pictureDialog.open()
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    Repeater {
                        model: panel.st.themes ?? []
                        Rectangle {
                            id: card
                            required property var modelData
                            width: Theme.scaled(220)
                            height: Theme.scaled(130)
                            radius: Theme.controlRadius
                            color: Theme.surface
                            border.width: 2
                            border.color: panel.engineState.current_theme === modelData.path ? Theme.accent : "transparent"
                            Image {
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 4 }
                                height: parent.height - Theme.scaled(34)
                                fillMode: Image.PreserveAspectFit
                                cache: false
                                asynchronous: true
                                source: card.modelData.preview + "#" + panel.st.previewRevision
                            }
                            TrText {
                                anchors { left: parent.left; right: parent.right; bottom: parent.bottom; margins: 6 }
                                text: card.modelData.name
                                wrapMode: Text.NoWrap
                                elide: Text.ElideRight
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: panel.send("theme", [card.modelData.path])
                            }
                            TrButton {
                                visible: card.modelData.custom === true
                                anchors { right: parent.right; top: parent.top; margins: 4 }
                                label: "×"
                                implicitWidth: Theme.scaled(26)
                                Accessible.name: panel.tr("Quitar tema")
                                onClicked: panel.send("remove-theme", [card.modelData.path])
                            }
                        }
                    }
                }
            }

            // Visuales
            TrPage {
                TrText {
                    Layout.fillWidth: true
                    text: panel.tr("Los visualizadores usan el audio que suena (PulseAudio o PipeWire) y se dibujan sobre el tema actual.")
                    color: Theme.muted
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    TrButton {
                        label: panel.tr("Sin visualizador")
                        active: !panel.st.playing
                        onClicked: panel.send("visual", ["off"])
                    }
                    Repeater {
                        model: panel.st.visuals ?? []
                        TrButton {
                            required property var modelData
                            label: modelData.title
                            active: panel.st.playing === modelData.id
                            onClicked: panel.send("visual", [modelData.id])
                        }
                    }
                }
                TrButton {
                    label: panel.tr("Seguir los colores de swayshell")
                    active: panel.st.followAccent === true
                    onClicked: panel.send("follow-accent", [panel.st.followAccent === true ? "off" : "on"])
                }
                TrButton {
                    label: panel.tr("Enviar los colores actuales a la pantalla")
                    onClicked: panel.pushPalette()
                }
            }

            // Consumo
            TrPage {
                TrRow { label: panel.tr("CPU"); value: panel.number(panel.metrics.cpu, "%") + "  " + panel.number(panel.metrics.cpuTemp, "°C") + "  " + panel.number(panel.metrics.cpuGHz, "GHz", 1) }
                TrRow { label: panel.tr("GPU"); value: panel.number(panel.metrics.gpu, "%") + "  " + panel.number(panel.metrics.gpuTemp, "°C") }
                TrRow { label: panel.tr("Memoria"); value: panel.number(panel.metrics.ram, "%") + "  " + panel.number(panel.metrics.ramUsedGiB, "GiB", 1) + " / " + panel.number(panel.metrics.ramTotalGiB, "GiB", 1) }
                TrRow { label: panel.tr("Temperatura de la RAM"); value: panel.number(panel.metrics.ramTemp, "°C") }
                TrRow { label: panel.tr("Consumo de la CPU"); value: panel.number(panel.metrics.cpuPower, "W", 1) }
                TrRow { label: panel.tr("Consumo de la GPU"); value: panel.number(panel.metrics.gpuPower, "W", 1) }
                TrRow {
                    label: panel.tr("Consumo total")
                    value: panel.number(panel.metrics.power, "W") + (panel.metrics.powerEstimated ? " (" + panel.tr("estimado") + ")" : "")
                }
                TrText {
                    Layout.fillWidth: true
                    text: panel.tr("Sin permisos de administrador, el consumo de la CPU solo aparece si el núcleo deja leer el contador RAPL; el de NVIDIA no está disponible. Puedes activar una estimación del consumo del equipo.")
                    color: Theme.muted
                }
                TrButton {
                    label: panel.tr("Estimar el consumo del equipo")
                    active: panel.engineState.estimate?.enabled === true
                    onClicked: panel.send("estimate", ["enabled", panel.engineState.estimate?.enabled === true ? "off" : "on"])
                }
                TrText { text: panel.tr("Placa base"); color: Theme.muted }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    Repeater {
                        model: ["itx", "matx", "atx", "eatx"]
                        TrButton {
                            required property string modelData
                            label: modelData.toUpperCase()
                            active: panel.engineState.estimate?.board === modelData
                            onClicked: panel.send("estimate", ["board", modelData])
                        }
                    }
                }
                TrText { text: panel.tr("Refrigeración"); color: Theme.muted }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    Repeater {
                        model: [{ id: "air", text: "Aire" }, { id: "pump", text: "Bomba" }, { id: "pumpRgb", text: "Bomba RGB" }]
                        TrButton {
                            required property var modelData
                            label: panel.tr(modelData.text)
                            active: panel.engineState.estimate?.cooler === modelData.id
                            onClicked: panel.send("estimate", ["cooler", modelData.id])
                        }
                    }
                }
                TrText { text: panel.tr("Eficiencia de la fuente"); color: Theme.muted }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    Repeater {
                        model: ["none", "80plus", "bronze", "silver", "gold", "platinum", "titanium"]
                        TrButton {
                            required property string modelData
                            label: modelData === "none" ? panel.tr("Sin pérdidas") : modelData
                            active: panel.engineState.estimate?.psu === modelData
                            onClicked: panel.send("estimate", ["psu", modelData])
                        }
                    }
                }
                Repeater {
                    model: [{ key: "fans", text: "Ventiladores", max: 20 }, { key: "rgbFans", text: "Ventiladores RGB", max: 20 },
                            { key: "rgbStrips", text: "Tiras RGB", max: 20 }, { key: "dimms", text: "Módulos de RAM", max: 8 }]
                    RowLayout {
                        id: counter
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: Theme.spacing
                        TrText { text: panel.tr(counter.modelData.text); Layout.preferredWidth: Theme.scaled(190); color: Theme.muted }
                        TrButton {
                            label: "−"
                            implicitWidth: Theme.scaled(30)
                            onClicked: panel.send("estimate", [counter.modelData.key, String(Math.max(0, (panel.engineState.estimate?.[counter.modelData.key] ?? 0) - 1))])
                        }
                        TrText { text: String(panel.engineState.estimate?.[counter.modelData.key] ?? 0); Layout.preferredWidth: Theme.scaled(30); horizontalAlignment: Text.AlignHCenter }
                        TrButton {
                            label: "+"
                            implicitWidth: Theme.scaled(30)
                            onClicked: panel.send("estimate", [counter.modelData.key, String(Math.min(counter.modelData.max, (panel.engineState.estimate?.[counter.modelData.key] ?? 0) + 1))])
                        }
                    }
                }
            }

            // Sistema
            TrPage {
                TrText { text: panel.tr("Motor"); font.bold: true }
                TrRow {
                    label: panel.tr("Compilado")
                    value: panel.sys.engine ? (panel.sys.engine.built ? (panel.sys.engine.current ? panel.tr("Sí, al día") : panel.tr("Sí, pero desactualizado")) : panel.tr("No")) : "—"
                }
                TrText {
                    Layout.fillWidth: true
                    text: panel.tr("Compilar necesita g++, pkg-config, Qt 6 y libusb de los repositorios de Fedora (qt6-qtbase-devel, libusb1-devel, gcc-c++). El módulo no instala paquetes; el resultado queda en tu carpeta de caché.")
                    color: Theme.muted
                }
                TrButton {
                    label: runner.busy && runner.current?.tag === "build" ? panel.tr("Compilando…") : panel.tr("Compilar el motor")
                    enabled: !(runner.busy && runner.current?.tag === "build")
                    onClicked: runner.run("build", ["build"])
                }

                TrText { text: panel.tr("Servicio de usuario"); font.bold: true }
                TrRow {
                    label: panel.tr("Estado")
                    value: panel.sys.service ? (panel.sys.service.installed ? panel.tr("Instalado") + ", " + (panel.sys.service.enabled ? panel.tr("activado") : panel.tr("no activado")) + ", " + (panel.sys.service.active ? panel.tr("en marcha") : panel.tr("parado")) : panel.tr("No instalado")) : "—"
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: Theme.spacing
                    TrButton { label: panel.tr("Activar servicio"); onClicked: runner.run("service-enable", ["service-enable"]) }
                    TrButton { label: panel.tr("Desactivar servicio"); onClicked: runner.run("service-disable", ["service-disable"]) }
                    TrButton { label: panel.tr("Iniciar"); onClicked: runner.run("service-start", ["service-start"]) }
                    TrButton { label: panel.tr("Parar"); onClicked: runner.run("service-stop", ["service-stop"]) }
                    TrButton { label: panel.tr("Reiniciar"); onClicked: runner.run("service-restart", ["service-restart"]) }
                }

                TrText { text: panel.tr("Permiso USB (una sola vez)"); font.bold: true }
                TrText {
                    Layout.fillWidth: true
                    text: panel.tr("Para que tu usuario pueda hablar con la pantalla hace falta una regla udev. Ejecútala una vez en una terminal; pedirá sudo.")
                    color: Theme.muted
                }
                TextEdit {
                    Layout.fillWidth: true
                    readOnly: true
                    selectByMouse: true
                    wrapMode: TextEdit.WrapAnywhere
                    textFormat: TextEdit.PlainText
                    color: Theme.accent
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    // Orden ya escapada por el módulo (rutas con espacios o metacaracteres).
                    text: panel.sys.udevCommand ?? "—"
                }

                TrText { text: panel.tr("Modelos compatibles"); font.bold: true }
                Repeater {
                    model: panel.sys.models ?? []
                    TrText {
                        required property var modelData
                        text: modelData.name + " (" + modelData.id + ")"
                    }
                }
                TrText { text: panel.tr("Versión") + ": " + (panel.sys.version ?? "—"); color: Theme.muted }
            }
        }
    }
}
