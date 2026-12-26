import QtQuick
import Quickshell.Io

// Sustituto de QtQuick.Dialogs.FileDialog (el real necesita una ventana y un
// diálogo nativo, que no hay con QT_QPA_PLATFORM=offscreen). Solo tiene lo que
// usa Panel.qml: open() hace visible el diálogo, accept() y reject() lo cierran
// (accept emite accepted con `selectedFile`). Cada instancia se anota en
// Probe.dialogs para que la prueba pueda abrir y cerrar cada una.
QtObject {
    id: stub
    property string title: ""
    property var nameFilters: []
    property url selectedFile: "file:///no-existe/elegido.json"
    property bool visible: false
    signal accepted()
    signal rejected()

    function open() {
        visible = true;
    }

    function close() {
        visible = false;
    }

    function accept() {
        visible = false;
        accepted();
    }

    function reject() {
        visible = false;
        rejected();
    }

    Component.onCompleted: Probe.dialogs = Probe.dialogs.concat([stub])
}
