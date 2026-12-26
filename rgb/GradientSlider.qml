import QtQuick
import QtQuick.Controls.Basic
import qs.core

// Deslizador del tema. Con `stops` (7 colores) la pista muestra un degradado.
// `committed` se emite al soltar o, con teclado, tras una breve pausa.
Slider {
    id: control

    property string label: ""
    property var stops: []
    signal committed(real value)

    focusPolicy: Qt.StrongFocus
    implicitHeight: Theme.sliderHeight
    opacity: enabled ? 1 : Theme.disabledControlOpacity
    Accessible.name: label
    Accessible.role: Accessible.Slider

    onPressedChanged: {
        if (!pressed)
            control.committed(control.value);
    }
    onMoved: {
        if (!pressed)
            keyboardPause.restart();
    }

    Timer {
        id: keyboardPause
        interval: 400
        onTriggered: control.committed(control.value)
    }

    background: Rectangle {
        x: control.leftPadding
        y: Math.round((control.height - height) / 2)
        width: control.availableWidth
        height: control.stops.length === 7 ? Math.round(Theme.sliderHandleSize * 1.2) : Theme.sliderTrackHeight
        radius: Math.min(Theme.controlRadius, height / 2)
        color: Theme.surface
        border.width: control.stops.length === 7 ? 1 : 0
        border.color: Theme.muted

        Rectangle {
            visible: control.stops.length !== 7
            width: control.visualPosition * parent.width
            height: parent.height
            radius: parent.radius
            color: Theme.accent
        }
        Rectangle {
            visible: control.stops.length === 7
            anchors.fill: parent
            anchors.margins: 1
            radius: Math.max(0, parent.radius - 1)
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0 / 6; color: control.stops.length === 7 ? control.stops[0] : "black" }
                GradientStop { position: 1 / 6; color: control.stops.length === 7 ? control.stops[1] : "black" }
                GradientStop { position: 2 / 6; color: control.stops.length === 7 ? control.stops[2] : "black" }
                GradientStop { position: 3 / 6; color: control.stops.length === 7 ? control.stops[3] : "black" }
                GradientStop { position: 4 / 6; color: control.stops.length === 7 ? control.stops[4] : "black" }
                GradientStop { position: 5 / 6; color: control.stops.length === 7 ? control.stops[5] : "black" }
                GradientStop { position: 6 / 6; color: control.stops.length === 7 ? control.stops[6] : "black" }
            }
        }
    }

    handle: Rectangle {
        x: control.leftPadding + control.visualPosition * (control.availableWidth - width)
        y: Math.round((control.height - height) / 2)
        width: Math.round(Theme.sliderHandleSize * 1.5)
        height: width
        radius: width / 2
        color: Theme.text
        border.width: control.visualFocus ? 3 : 1
        border.color: control.visualFocus ? Theme.accent : Theme.muted
    }
}
