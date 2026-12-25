pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as Controls
import qs.core
import "Text.js" as Words
import "View.js" as View

// Solo pinta y reenvía: la lógica (textos, qué se guarda al pulsar, cuándo vuelve el campo de modelo a lo
// vigente) está en View.js, que prueban tests/test_logic.py con node.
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
                                              backend.configInvalid)

    // Se pide al abrir el panel y nunca con él cerrado: no hay temporizadores.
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
                text: panel.tr("roles")
                color: Theme.text
                font.family: Theme.fontFamily
                font.pixelSize: Theme.bodyFontSize
                font.bold: true
            }

            Repeater {
                model: backend.loaded ? panel.roleIds : []

                Column {
                    id: roleRow
                    required property string modelData
                    readonly property var role: View.roleOf(backend.roles, modelData)
                    // Cuántas veces se ha tecleado en el campo de modelo y cuántas llevaba al enviar el último
                    // guardado de este papel: si siguió tecleando, la confirmación no pisa lo nuevo (View.followsSaved).
                    property int edits: 0
                    property int sentEdits: 0
                    // Lo último que se envió de este papel: mientras su guardado no termina (backend.saving), eso
                    // y no lo guardado es lo vigente (View.effectiveRole).
                    property var lastChoice: null
                    // Para qué agente se tecleó lo que hay en el campo ("" mientras el campo sigue lo vigente). Se anota
                    // en la primera pulsación tras enlazar el campo y no cambia hasta que se vuelve a enlazar (follow):
                    // un modelo tecleado es de ese agente y de ningún otro (View.ownsTyped, regla en View.js).
                    property string typedAgent: ""
                    width: column.width
                    spacing: Theme.spacing / 2

                    // Lo vigente de este papel (lo guardado o, con un guardado suyo sin terminar, lo último enviado).
                    // Es lo que leen la selección visible, la lista de esfuerzos, el aviso del modelo, el campo de modelo
                    // mientras nadie teclea, el botón de abrir, los clics de agente y esfuerzo y la salida del campo:
                    // solo esta función lee `role` (lo guardado), para construirlo; nada más parte de ello a secas.
                    function effective(): var {
                        return View.effectiveRole(roleRow.role, backend.saving(roleRow.modelData), roleRow.lastChoice);
                    }

                    // Lo que muestra el campo de modelo mientras nadie teclea: el modelo vigente, no el guardado (con un
                    // guardado suyo en vuelo, lo guardado es aún el del agente anterior). Es también a lo que vuelve
                    // el campo cuando se enlaza de nuevo.
                    function shownModel(): string {
                        return View.shownModel(roleRow.effective());
                    }

                    // Único camino a setRole desde esta fila (la otra llamada al backend de la fila es abrir el agente):
                    // anota hasta dónde se había tecleado al enviar y qué.
                    function save(choice): void {
                        roleRow.sentEdits = roleRow.edits;
                        roleRow.lastChoice = choice;
                        backend.setRole(choice.role, choice.agent, choice.model, choice.effort);
                    }

                    // El campo de modelo vuelve a seguir lo vigente y deja de tener texto tecleado. Es la única vía para
                    // enlazarlo de nuevo, para que typedAgent y el enlace nunca digan cosas distintas.
                    function follow(): void {
                        modelField.text = Qt.binding(() => roleRow.shownModel());
                        roleRow.typedAgent = "";
                    }

                    Row {
                        spacing: Theme.spacing
                        Text {
                            text: panel.tr("role_" + roleRow.modelData)
                            color: Theme.text
                            font.family: Theme.fontFamily
                            font.pixelSize: Theme.bodyFontSize
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        Pill {
                            label: panel.tr("open")
                            // Mientras el papel se guarda no se abre: `launch` toma el agente de aquí y el modelo y el
                            // esfuerzo de lo guardado, y mezclaría el agente nuevo con la configuración anterior (o al revés).
                            enabled: !backend.saving(roleRow.modelData)
                                && View.canOpen(backend.agents, roleRow.effective().agent, backend.terminal)
                            onClicked: backend.openAgent(roleRow.effective().agent, roleRow.modelData)
                        }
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
                                    // Otro agente: lo tecleado se descarta (el modelo es de cada proveedor) y se envía
                                    // vacío; el campo vuelve a seguir lo vigente para mostrar lo enviado, no lo tecleado
                                    // (si no, al salir del campo o al confirmarse se guardaría con el agente nuevo).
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
                        placeholderText: panel.tr("model")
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
                                // Sin cambio respecto de lo último enviado, que aún no terminó de guardarse: no se
                                // enlaza (lo guardado es todavía el valor anterior), pero lo tecleado ya es lo enviado.
                                roleRow.sentEdits = roleRow.edits;
                            else
                                // Sin cambio respecto de lo guardado (también si se tecleó y se volvió al mismo
                                // texto) y sin guardado pendiente: el campo vuelve a seguir lo vigente (que ahora es
                                // lo guardado), para que Actualizar lo muestre y un clic posterior no guarde un
                                // modelo viejo encima.
                                roleRow.follow();
                        }

                        // Teclear por sí solo NO rompe el enlace de `text` (en Qt solo lo rompe una asignación desde
                        // JS): se rompe aquí a propósito, para que Actualizar o el guardado de otro papel (que
                        // reasignan `roles`) no devuelvan el campo a lo guardado y borren lo tecleado. El agente vigente
                        // se anota solo en la primera pulsación tras enlazar el campo (typedAgent): no se vuelve a anotar.
                        onTextEdited: {
                            modelField.text = modelField.text;
                            roleRow.edits++;
                            if (roleRow.typedAgent === "")
                                roleRow.typedAgent = roleRow.effective().agent;
                        }

                        // El campo vuelve a seguir lo vigente (regla completa en View.js) al pulsar otro agente, al salir
                        // del campo sin cambio y sin guardado pendiente, cuando el backend confirma el guardado de ESTE
                        // papel sin que se haya vuelto a teclear desde que se envió (onRoleSaved) y cuando termina una
                        // orden y lo vigente es otro agente que aquel para el que se tecleó (onCommandEnded). Un guardado
                        // rechazado o que no arrancó, Actualizar y los demás papeles no tocan lo tecleado para el agente
                        // vigente: se conserva, para poder corregirlo.
                        Connections {
                            target: backend
                            function onRoleSaved(role: string): void {
                                if (View.followsSaved(role, roleRow.modelData, roleRow.edits, roleRow.sentEdits))
                                    roleRow.follow();
                            }

                            // Un cambio de agente rechazado o que no arrancó, o Actualizar con otro agente guardado desde
                            // fuera, dejan lo vigente en otro agente que aquel para el que se tecleó: se descarta lo
                            // tecleado y el campo vuelve a lo vigente en ese mismo momento. Lo que se teclee después es
                            // del agente vigente.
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
