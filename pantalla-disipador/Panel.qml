import QtQuick
import qs.core
import "Textos.js" as Textos
import "Estado.js" as Estado

// Opened by the user. Opening asks for one check; enabling or disabling the service happens
// only on a click. The panel only asks (Estado.start): the bar widget runs the helper, so closing
// the panel never cuts an action short and the widget shows its result.
Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    signal closeRequested()

    readonly property string language: I18n.selectedLanguage
    property var report: Estado.get()
    // What the helper is doing for the user: "estado", "activar", "desactivar" or "".
    property string action: Estado.action()
    property string errorCode: Estado.error()
    readonly property bool busy: action !== ""
    readonly property var subscriber: function () {
        panel.report = Estado.get();
        panel.action = Estado.action();
        panel.errorCode = Estado.error();
    }

    readonly property string serviceState: report.ok === true ? report.servicio : "unchecked"
    readonly property string deviceState: report.ok === true && report.dispositivo ? report.dispositivo : ""
    // The helper names the permissions script of the authorized copy it runs from (the one swayshell loads,
    // not the editable copy in the configuration folder); "" if it gave none.
    readonly property string permissionCommand: report.ok === true && typeof report.orden_permisos === "string" ? report.orden_permisos : ""

    implicitWidth: Theme.scaled(360)
    implicitHeight: column.implicitHeight + 2 * Theme.scaled(14)
    focus: true
    Keys.onEscapePressed: panel.closeRequested()

    // A value the helper or systemd may report; anything unlisted gets the fallback text.
    function label(prefix: string, key: string, fallback: string): string {
        return Textos.pick(prefix, key, fallback, panel.language);
    }

    // Only asks; the widget runs the helper (see Widget.qml and Estado.js).
    function start(name: string): void {
        Estado.start(name);
    }

    component ActionButton: Rectangle {
        id: button

        property string caption: ""
        property bool primary: false

        signal clicked()

        implicitHeight: Theme.scaled(32)
        implicitWidth: captionText.implicitWidth + Theme.scaled(24)
        radius: Theme.controlRadius
        color: primary ? Theme.accent : Theme.surface
        border.width: activeFocus || mouse.containsMouse ? 2 : 1
        border.color: Theme.accent
        opacity: enabled ? 1 : 0.5
        activeFocusOnTab: true
        Accessible.role: Accessible.Button
        Accessible.name: caption
        Keys.onReturnPressed: if (enabled) clicked()
        Keys.onEnterPressed: if (enabled) clicked()
        Keys.onSpacePressed: if (enabled) clicked()

        Text {
            id: captionText

            anchors.centerIn: parent
            text: button.caption
            textFormat: Text.PlainText
            color: button.primary ? Theme.accentText : Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
        }

        MouseArea {
            id: mouse

            anchors.fill: parent
            enabled: button.enabled
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: button.clicked()
        }
    }

    Column {
        id: column

        x: Theme.scaled(14)
        y: Theme.scaled(14)
        width: panel.width - 2 * Theme.scaled(14)
        spacing: Theme.scaled(10)

        Text {
            width: parent.width
            text: Textos.t("panel.title", panel.language)
            textFormat: Text.PlainText
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize + 2
            font.bold: true
            wrapMode: Text.WordWrap
        }

        Row {
            spacing: Theme.scaled(8)

            Text {
                text: Textos.t("panel.service", panel.language) + ":"
                textFormat: Text.PlainText
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            Text {
                text: panel.busy ? Textos.t(panel.action === "estado" ? "panel.checking" : "panel.working", panel.language)
                      : panel.serviceState === "unchecked" ? Textos.t("panel.unchecked", panel.language)
                      : panel.label("service", panel.serviceState, "unknown")
                textFormat: Text.PlainText
                color: panel.serviceState === "active" ? Theme.statusGood
                       : panel.serviceState === "failed" ? Theme.statusBad : Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
            }
        }

        Row {
            spacing: Theme.scaled(8)
            visible: panel.deviceState !== ""

            Text {
                text: Textos.t("panel.device", panel.language) + ":"
                textFormat: Text.PlainText
                color: Theme.muted
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
            }

            Text {
                text: panel.label("device", panel.deviceState, "disconnected")
                textFormat: Text.PlainText
                color: panel.deviceState === "found" ? Theme.statusGood
                       : panel.deviceState === "no_permission" ? Theme.statusWarn : Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
            }
        }

        Text {
            width: parent.width
            visible: panel.deviceState === "no_permission"
            text: Textos.permissionHint(panel.permissionCommand, panel.language)
            textFormat: Text.PlainText
            color: Theme.statusWarn
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            wrapMode: Text.WrapAnywhere
        }

        Text {
            width: parent.width
            visible: panel.errorCode !== ""
            text: panel.label("error", panel.errorCode, "salida_invalida")
            textFormat: Text.PlainText
            color: Theme.statusBad
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            wrapMode: Text.WordWrap
        }

        Flow {
            width: parent.width
            spacing: Theme.scaled(8)

            ActionButton {
                caption: Textos.t("button.activate", panel.language)
                primary: true
                enabled: !panel.busy && panel.serviceState !== "active"
                onClicked: panel.start("activar")
            }

            ActionButton {
                caption: Textos.t("button.deactivate", panel.language)
                enabled: !panel.busy && panel.serviceState !== "not-installed"
                onClicked: panel.start("desactivar")
            }

            ActionButton {
                caption: Textos.t("button.refresh", panel.language)
                enabled: !panel.busy
                onClicked: panel.start("estado")
            }
        }

        Text {
            width: parent.width
            text: Textos.t("hint.explicit", panel.language)
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            wrapMode: Text.WordWrap
        }

        Text {
            width: parent.width
            text: Textos.t("hint.update", panel.language)
            textFormat: Text.PlainText
            color: Theme.muted
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
            wrapMode: Text.WordWrap
        }
    }

    // Opening the panel is the user's request for one report.
    Component.onCompleted: {
        Estado.subscribe(subscriber);
        panel.start("estado");
    }
    Component.onDestruction: Estado.unsubscribe(subscriber)
}
