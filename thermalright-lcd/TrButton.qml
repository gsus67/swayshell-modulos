import QtQuick
import qs.core

// Botón del panel: pulsable con ratón y con teclado (Intro o espacio).
Rectangle {
    id: button
    property string label: ""
    property bool active: false
    signal clicked()

    implicitWidth: caption.implicitWidth + Theme.scaled(20)
    implicitHeight: Theme.scaled(30)
    radius: Theme.controlRadius
    color: active ? Theme.accent : Theme.surface
    border.width: 1
    border.color: activeFocus ? Theme.accent : Qt.rgba(Theme.text.r, Theme.text.g, Theme.text.b, 0.2)
    opacity: enabled ? 1 : 0.5
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: label

    Keys.onReturnPressed: if (enabled) button.clicked()
    Keys.onEnterPressed: if (enabled) button.clicked()
    Keys.onSpacePressed: if (enabled) button.clicked()

    TrText {
        id: caption
        anchors.centerIn: parent
        text: button.label
        color: button.active ? Theme.base : Theme.text
        wrapMode: Text.NoWrap
    }

    MouseArea {
        anchors.fill: parent
        enabled: button.enabled
        cursorShape: Qt.PointingHandCursor
        onClicked: button.clicked()
    }
}
