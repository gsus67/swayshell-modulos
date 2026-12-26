pragma Singleton
import QtQuick

// Solo lo que usa el panel; los valores no importan en estas pruebas.
QtObject {
    readonly property string themeName: "prueba"
    readonly property string fontFamily: "monospace"
    readonly property int bodyFontSize: 12
    readonly property int spacing: 8
    readonly property int controlRadius: 4
    readonly property color base: "#111111"
    readonly property color surface: "#222222"
    readonly property color text: "#dddddd"
    readonly property color muted: "#777777"
    readonly property color accent: "#3366cc"
    readonly property color statusGood: "#33cc66"
    readonly property color statusWarn: "#ccaa33"
    readonly property color critical: "#cc3333"

    function scaled(value) {
        return value;
    }
}
