import QtQuick
import QtQuick.Layouts
import qs.core

// Fila de «nombre: valor».
RowLayout {
    property string label: ""
    property string value: ""
    Layout.fillWidth: true
    spacing: Theme.spacing

    TrText {
        text: parent.label
        color: Theme.muted
        Layout.preferredWidth: Theme.scaled(190)
    }
    TrText {
        text: parent.value
        Layout.fillWidth: true
    }
}
