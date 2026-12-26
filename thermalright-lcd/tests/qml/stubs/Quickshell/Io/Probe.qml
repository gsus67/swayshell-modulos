pragma Singleton
import QtQuick

// Registro de las órdenes que el panel intentó lanzar. Ningún proceso real
// se ejecuta en estas pruebas.
QtObject {
    property var started: []
    // Diálogos de archivos creados por el panel (sustituto de FileDialog).
    property var dialogs: []
    // Cuántos Process y FileView (sustitutos) se han creado, se lancen o no: un
    // elemento que ni siquiera se crea no puede lanzar nada.
    property int processes: 0
    property int fileViews: 0
    // Respuesta JSON que el proceso sustituto entrega a cada orden.
    readonly property string defaultReply: "{\"ok\":false}"
    property string reply: defaultReply

    function reset() {
        started = [];
        dialogs = [];
        processes = 0;
        fileViews = 0;
        reply = defaultReply;
    }

    function count(fragment) {
        return started.filter(line => line.indexOf(fragment) >= 0).length;
    }
}
