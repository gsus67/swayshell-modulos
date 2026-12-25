import QtQuick
import qs.core
import "Text.js" as Words

// Solo el botón de la barra: no arranca ni consulta nada. Todo ocurre al abrir el panel.
BarModule {
    icon: Icons.glyph("terminal")
    tooltip: Words.t(I18n.selectedLanguage === "en" ? "en" : "es", "tooltip")
    hasPanel: true
}
