import QtQuick
import QtQuick.Controls.Basic
import qs.core
import "Strings.js" as Strings

// Selector de color: muestras, tono/saturación/luminosidad y hexadecimal.
// `committed(color)` solo se emite al soltar, pulsar una muestra o confirmar el texto.
Column {
    id: picker

    property string color: "#ffffff"
    property string language: "en"
    readonly property var presets: ["#ff0000", "#ff8000", "#ffd400", "#00ff00", "#00ffff",
        "#0000ff", "#8000ff", "#ff00ff", "#ffffff"]
    property real hue: 0
    property real saturation: 0
    property real lightness: 1
    readonly property string current: hex(Qt.hsva(hue, saturation, lightness, 1))
    signal committed(string color)

    spacing: Theme.spacing

    function hex(value: color): string {
        const part = n => ("0" + Math.round(n * 255).toString(16)).slice(-2);
        return "#" + part(value.r) + part(value.g) + part(value.b);
    }

    function load(text: string): void {
        if (!/^#[0-9a-fA-F]{6}$/.test(text))
            return;
        const parsed = Qt.color(text);
        // El tono de un gris no está definido: se conserva el último.
        if (parsed.hsvHue >= 0)
            hue = parsed.hsvHue;
        saturation = parsed.hsvSaturation;
        lightness = parsed.hsvValue;
    }

    function commit(text: string): void {
        load(text);
        committed(hex(Qt.hsva(hue, saturation, lightness, 1)));
    }

    function stops(kind: string): var {
        const result = [];
        for (let i = 0; i < 7; ++i) {
            const step = i / 6;
            result.push(kind === "hue" ? Qt.hsva(step * 0.999, 1, 1, 1)
                : kind === "saturation" ? Qt.hsva(hue, step, lightness, 1)
                : Qt.hsva(hue, saturation, step, 1));
        }
        return result;
    }

    onColorChanged: load(color)
    Component.onCompleted: load(color)

    Connections {
        target: picker
        function onCurrentChanged() {
            if (!field.activeFocus)
                field.text = picker.current;
        }
    }

    Row {
        spacing: Theme.spacing
        width: parent.width

        Rectangle {
            id: preview
            width: Theme.rowHeight
            height: Theme.rowHeight
            radius: Theme.controlRadius
            color: picker.current
            border.width: 1
            border.color: Theme.muted
            Accessible.role: Accessible.StaticText
            Accessible.name: picker.current
        }

        TextField {
            id: field
            width: parent.width - preview.width - Theme.spacing
            height: Theme.rowHeight
            text: picker.current
            maxLength: 7
            selectByMouse: true
            color: Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.bodyFontSize
            validator: RegularExpressionValidator { regularExpression: /#?[0-9a-fA-F]{0,6}/ }
            Accessible.name: Strings.t(picker.language, "panel.hex")
            background: Rectangle {
                radius: Theme.controlRadius
                color: Theme.surface
                border.width: field.activeFocus ? 2 : 1
                border.color: field.activeFocus ? Theme.text : Theme.muted
            }
            onAccepted: {
                const value = text.charAt(0) === "#" ? text : "#" + text;
                if (/^#[0-9a-fA-F]{6}$/.test(value))
                    picker.commit(value.toLowerCase());
                else
                    text = picker.current;
            }
        }
    }

    GradientSlider {
        width: parent.width
        from: 0
        to: 1
        value: picker.hue
        label: Strings.t(picker.language, "panel.hue")
        stops: picker.stops("hue")
        onMoved: picker.hue = value
        onCommitted: picker.committed(picker.current)
    }

    GradientSlider {
        width: parent.width
        from: 0
        to: 1
        value: picker.saturation
        label: Strings.t(picker.language, "panel.saturation")
        stops: picker.stops("saturation")
        onMoved: picker.saturation = value
        onCommitted: picker.committed(picker.current)
    }

    GradientSlider {
        width: parent.width
        from: 0
        to: 1
        value: picker.lightness
        label: Strings.t(picker.language, "panel.value")
        stops: picker.stops("lightness")
        onMoved: picker.lightness = value
        onCommitted: picker.committed(picker.current)
    }

    Flow {
        width: parent.width
        spacing: Math.round(Theme.spacing / 2)

        Repeater {
            model: picker.presets

            Button {
                id: swatch
                required property string modelData
                width: Theme.rowHeight
                height: Theme.rowHeight
                focusPolicy: Qt.StrongFocus
                Accessible.name: Strings.t(picker.language, "panel.preset", {color: modelData})
                onClicked: picker.commit(modelData)
                background: Rectangle {
                    radius: Theme.controlRadius
                    color: swatch.modelData
                    border.width: swatch.visualFocus ? 3 : 1
                    border.color: swatch.visualFocus ? Theme.accent : Theme.muted
                }
            }
        }
    }
}
