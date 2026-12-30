pragma Singleton
import QtQuick

// Sustituto de los iconos del shell: el glifo es reconocible por su nombre, para que la
// prueba compruebe que Widget.qml pide el icono que debe.
QtObject {
    property bool useNerd: true
    function glyph(name: string): string {
        return "glifo:" + name;
    }
}
