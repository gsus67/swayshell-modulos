import QtQuick
import qs.core

// No consulta ni arranca nada: todo ocurre al abrir el panel o con una acción del usuario.
BarModule {
    id: widget
    icon: Icons.glyph("system")
    tooltip: I18n.selectedLanguage === "en" ? "Thermalright screen" : "Pantalla Thermalright"
}
