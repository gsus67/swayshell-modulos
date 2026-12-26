import QtQuick

QtObject {
    property string path: ""
    property bool blockLoading: false

    function text() {
        return "{}";
    }

    Component.onCompleted: Probe.fileViews = Probe.fileViews + 1
}
