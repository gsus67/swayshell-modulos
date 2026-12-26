import QtQuick

// Sustituto de la base de los módulos de la barra: las mismas propiedades obligatorias
// y las que usa Widget.qml, sin botón ni nada que arranque algo. Sirve para cargar
// Widget.qml en el motor QML real y comprobar que, al cargarse, no lanza ni programa nada.
Item {
    id: module

    required property var settings
    required property var screen
    required property var services

    property string icon: ""
    property string tooltip: ""
    property string text: ""
    property bool hasPanel: false

    signal togglePanel()
}
