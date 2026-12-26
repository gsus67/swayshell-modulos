import QtQuick
import QtQuick.Controls.Basic
import qs.core

// Botón con el aspecto del tema; también hace de selector (accented).
Button {
    id: chip

    property bool accented: false
    // Muestra de color opcional a la izquierda del texto.
    property color swatch: "transparent"
    property bool showSwatch: false

    implicitHeight: Theme.rowHeight
    implicitWidth: Math.max(implicitHeight, label.implicitWidth + 2 * Theme.spacing
        + (showSwatch ? swatchBox.width + Theme.spacing : 0))
    focusPolicy: Qt.StrongFocus
    font.family: Theme.fontFamily
    font.pixelSize: Theme.bodyFontSize
    opacity: enabled ? 1 : Theme.disabledControlOpacity
    Accessible.name: text

    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight
        Row {
            id: row
            spacing: Theme.spacing
            anchors.centerIn: parent
            Rectangle {
                id: swatchBox
                visible: chip.showSwatch
                width: chip.showSwatch ? Math.round(Theme.bodyFontSize * 1.1) : 0
                height: width
                radius: Math.min(Theme.controlRadius, width / 2)
                color: chip.swatch
                border.width: 1
                border.color: Theme.muted
                anchors.verticalCenter: parent.verticalCenter
            }
            Text {
                id: label
                text: chip.text
                // Los nombres de aparatos y modos vienen de OpenRGB: nunca se interpretan como marcado.
                textFormat: Text.PlainText
                font: chip.font
                color: chip.accented ? Theme.accentText : Theme.text
                elide: Text.ElideRight
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }

    background: Rectangle {
        radius: Theme.controlRadius
        color: chip.accented ? Theme.accent : (chip.down ? Theme.panelInsetSurface : Theme.surface)
        border.width: chip.visualFocus ? 2 : 1
        border.color: chip.visualFocus ? Theme.text : Theme.muted
    }
}
