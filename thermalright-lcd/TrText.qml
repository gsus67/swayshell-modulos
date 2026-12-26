import QtQuick
import qs.core

// Texto plano del módulo: nunca interpreta marcado de lo que muestra.
Text {
    color: Theme.text
    font.family: Theme.fontFamily
    font.pixelSize: Theme.bodyFontSize
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    elide: Text.ElideNone
}
