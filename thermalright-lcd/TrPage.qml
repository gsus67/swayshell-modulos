import QtQuick
import QtQuick.Layouts
import qs.core

// Página con desplazamiento: el contenido se apila en una columna.
Flickable {
    id: page
    default property alias content: column.data
    clip: true
    contentWidth: width
    contentHeight: column.implicitHeight
    boundsBehavior: Flickable.StopAtBounds

    ColumnLayout {
        id: column
        width: page.width
        spacing: Theme.spacing
    }
}
