import QtQuick
import QtQuick.Controls.Basic
import qs.core

// Interruptor con el aspecto del tema.
Switch {
    id: control

    focusPolicy: Qt.StrongFocus
    font.family: Theme.fontFamily
    font.pixelSize: Theme.bodyFontSize
    implicitHeight: Theme.rowHeight
    opacity: enabled ? 1 : Theme.disabledControlOpacity
    Accessible.name: text

    indicator: Rectangle {
        implicitWidth: Math.round(Theme.rowHeight * 1.3)
        implicitHeight: Math.round(Theme.rowHeight * 0.7)
        x: control.leftPadding
        y: Math.round((control.height - height) / 2)
        radius: height / 2
        color: control.checked ? Theme.accent : Theme.surface
        border.width: control.visualFocus ? 2 : 1
        border.color: control.visualFocus ? Theme.text : Theme.muted

        Rectangle {
            width: parent.height - 6
            height: width
            radius: width / 2
            y: 3
            x: control.checked ? parent.width - width - 3 : 3
            color: control.checked ? Theme.accentText : Theme.text
        }
    }

    contentItem: Text {
        text: control.text
        // El texto puede incluir nombres de aparatos (terceros): nunca se interpreta como marcado.
        textFormat: Text.PlainText
        font: control.font
        color: Theme.text
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
        leftPadding: control.indicator.width + Theme.spacing
    }
}
