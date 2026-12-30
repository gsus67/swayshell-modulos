pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Controls
import qs.core
import "../core/ui/Text.js" as Words
import "../core/ui/View.js" as View

Item {
    id: panel

    required property var settings
    required property var screen
    required property var services

    readonly property string language: I18n.selectedLanguage === "en" ? "en" : "es"
    readonly property var roleIds: View.ROLE_IDS
    readonly property int maxHeight: panel.screen && panel.screen.height > 0
        ? Math.round(panel.screen.height * 0.8) : Theme.scaled(560)

    implicitWidth: Theme.scaled(380)
    implicitHeight: Math.min(panel.maxHeight, column.implicitHeight + 2 * Theme.spacing)

    function tr(key: string, values): string { return Words.t(panel.language, key, values); }

    readonly property var banner: View.banner(panel.language, backend.error, backend.notice, backend.terminal,
                                              backend.configInvalid, backend.terminalName)

    Component.onCompleted: backend.refresh()

    Backend { id: backend }

    component Pill: Rectangle {
        id: pill
        property string label: ""
        property bool selected: false
        signal clicked()
        implicitWidth: caption.implicitWidth + 2 * Theme.spacing
        implicitHeight: Theme.bodyFontSize + Theme.spacing
        radius: Theme.controlRadius
        opacity: pill.enabled ? 1 : 0.5
        color: pill.selected ? Theme.accent : (area.containsMouse && pill.enabled ? Theme.barHover : Theme.surface)
        border.color: Theme.panelOutline
        border.width: Theme.borderWidth
        Text {
            textFormat: Text.PlainText
            id: caption
            anchors.centerIn: parent
            text: pill.label
            color: pill.selected ? Theme.accentText : Theme.text
            font.family: Theme.fontFamily
            font.pixelSize: Theme.labelFontSize
        }
        MouseArea {
            id: area
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: pill.clicked()
        }
    }

    component Caption: Text {
        textFormat: Text.PlainText
        color: Theme.muted
        font.family: Theme.fontFamily
        font.pixelSize: Theme.labelFontSize
        wrapMode: Text.WordWrap
    }

    Flickable {
        anchors.fill: parent
        anchors.margins: Theme.spacing
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds

        Column {
            id: column
            width: parent.width
            spacing: Theme.spacing

            Row {
                spacing: Theme.spacing
                Text {
                    textFormat: Text.PlainText
                    text: panel.tr("agents")
                    color: Theme.text
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.bodyFontSize
                    font.bold: true
                    anchors.verticalCenter: parent.verticalCenter
                }
                Pill {
                    label: panel.tr("refresh")
                    enabled: !backend.usageLoading
                    onClicked: backend.refresh()
                }
            }

            Caption {
                width: parent.width
                visible: panel.banner.visible
                color: panel.banner.isError ? Theme.critical : Theme.muted
                text: panel.banner.text
            }

            Caption {
                visible: !backend.loaded && backend.error === ""
                text: panel.tr("loading")
            }

            Repeater {
                model: backend.agents

                Rectangle {
                    id: agentRow
                    required property var modelData
                    width: column.width
                    implicitHeight: info.implicitHeight + Theme.spacing
                    color: Theme.surface
                    radius: Theme.controlRadius

                    Column {
                        id: info
                        anchors {
                            left: parent.left; right: openButton.left; verticalCenter: parent.verticalCenter
                            margins: Theme.spacing
                        }
                        Text {
                            textFormat: Text.PlainText
                            width: parent.width
                            elide: Text.ElideRight
                            text: agentRow.modelData.name + (agentRow.modelData.version !== "" ? "  " + agentRow.modelData.version : "")
                            color: agentRow.modelData.installed ? Theme.text : Theme.muted
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                        }
                        Caption {
                            width: parent.width
                            text: agentRow.modelData.installed
                                ? View.usageLine(panel.language, backend.usage, agentRow.modelData.id, backend.usageLoading)
                                : panel.tr("not_installed")
                        }
                    }
                    Pill {
                        id: openButton
                        anchors { right: parent.right; rightMargin: Theme.spacing; verticalCenter: parent.verticalCenter }
                        label: panel.tr("open")
                        enabled: View.canOpen(backend.agents, agentRow.modelData.id, backend.terminal)
                        onClicked: backend.openAgent(agentRow.modelData.id, "")
                    }
                }
            }

            Text {
                textFormat: Text.PlainText
                text: panel.tr("roles")
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
            }

            Flow {
                width: parent.width
                spacing: Theme.spacing / 2
                visible: backend.loaded
                Pill {
                    label: panel.tr("recommend")
                    enabled: !backend.recommending
                    onClicked: backend.recommend()
                }
                Pill {
                    label: panel.tr("role_code2")
                    selected: View.isActive(backend.roles, "code2")
                    enabled: !backend.switchingSecond
                    onClicked: backend.setSecondCoder(!selected)
                }
            }

            Repeater {
                model: backend.loaded ? panel.roleIds : []

                Column {
                    id: roleRow
                    required property string modelData
                    readonly property bool active: View.isActive(backend.roles, roleRow.modelData)
                    readonly property bool locked: backend.recommending
                        || (roleRow.modelData === "code2" && backend.switchingSecond)
                    visible: roleRow.active
                    enabled: !roleRow.locked
                    onActiveChanged: {
                        roleRow.follow();
                    }
                    readonly property var role: View.roleOf(backend.roles, modelData)
                    property int edits: 0
                    property int sentEdits: 0
                    property var lastChoice: null
                    property string typedAgent: ""
                    width: column.width
                    spacing: Theme.spacing / 2

                    function effective(): var {
                        return View.effectiveRole(roleRow.role, backend.saving(roleRow.modelData), roleRow.lastChoice);
                    }

                    function shownModel(): string {
                        return View.shownModel(roleRow.effective());
                    }

                    function save(choice): void {
                        if (roleRow.locked)
                            return;
                        roleRow.sentEdits = roleRow.edits;
                        roleRow.lastChoice = choice;
                        backend.setRole(choice.role, choice.agent, choice.model, choice.effort);
                    }

                    function follow(): void {
                        modelField.text = Qt.binding(() => roleRow.shownModel());
                        roleRow.typedAgent = "";
                    }

                    Row {
                        spacing: Theme.spacing
                        Text {
                            textFormat: Text.PlainText
                            text: panel.tr("role_" + roleRow.modelData)
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Pill {
                            label: panel.tr("open")
                            enabled: !backend.saving(roleRow.modelData)
                                && View.canOpen(backend.agents, roleRow.effective().agent, backend.terminal)
                            onClicked: backend.openAgent(roleRow.effective().agent, roleRow.modelData)
                        }
                    }
                    Caption {
                        width: parent.width
                        visible: text !== ""
                        text: View.roleWarnings(panel.language, backend.warnings, roleRow.modelData)
                    }
                    Flow {
                        width: parent.width
                        spacing: Theme.spacing / 2
                        Repeater {
                            model: backend.agents
                            Pill {
                                required property var modelData
                                label: modelData.name
                                selected: roleRow.effective().agent === modelData.id
                                enabled: modelData.installed || selected
                                onClicked: {
                                    const current = roleRow.effective();
                                    const choice = View.agentChoice(backend.agents, current, roleRow.modelData,
                                                                    modelData.id, modelField.text);
                                    roleRow.save(choice);
                                    if (View.changesAgent(current, choice))
                                        roleRow.follow();
                                }
                            }
                        }
                    }
                    Flow {
                        width: parent.width
                        spacing: Theme.spacing / 2
                        Repeater {
                            model: View.effortsOf(backend.agents, roleRow.effective().agent)
                            Pill {
                                required property string modelData
                                label: modelData
                                selected: roleRow.effective().effort === modelData
                                onClicked: {
                                    const choice = View.effortChoice(roleRow.effective(), roleRow.modelData,
                                                                     modelField.text, modelData);
                                    roleRow.save(choice);
                                }
                            }
                        }
                    }
                    Caption {
                        width: parent.width
                        visible: View.needsModelNote(backend.agents, roleRow.effective())
                        text: panel.tr("effort_needs_model")
                    }
                    Controls.TextField {
                        id: modelField
                        width: parent.width
                        text: roleRow.shownModel()
                        placeholderText: Words.t(panel.language, "model")
                        color: Theme.text
                        placeholderTextColor: Theme.muted
                        font.family: Theme.fontFamily
                        font.pixelSize: Theme.labelFontSize
                        maximumLength: 64
                        background: Rectangle {
                            color: Theme.surface
                            radius: Theme.controlRadius
                            border.color: Theme.panelOutline
                            border.width: Theme.borderWidth
                        }
                        onEditingFinished: {
                            const saving = backend.saving(roleRow.modelData);
                            const edit = View.modelEdit(roleRow.effective(), roleRow.modelData, modelField.text);
                            if (edit !== null)
                                roleRow.save(edit);
                            else if (View.unchangedAction(saving) === "adopt")
                                roleRow.sentEdits = roleRow.edits;
                            else
                                roleRow.follow();
                        }

                        onTextEdited: {
                            modelField.text = modelField.text;
                            roleRow.edits++;
                            if (roleRow.typedAgent === "")
                                roleRow.typedAgent = roleRow.effective().agent;
                        }

                        Connections {
                            target: backend
                            function onRoleSaved(role: string): void {
                                if (View.followsSaved(role, roleRow.modelData, roleRow.edits, roleRow.sentEdits))
                                    roleRow.follow();
                            }

                            function onRolesReplaced(): void {
                                roleRow.follow();
                            }

                            function onCommandEnded(): void {
                                if (!View.ownsTyped(roleRow.effective(), roleRow.typedAgent))
                                    roleRow.follow();
                            }
                        }
                    }
                }
            }
        }
    }
}
