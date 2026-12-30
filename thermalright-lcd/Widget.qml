import QtQuick
import qs.core

// No consulta ni arranca nada: todo ocurre al abrir el panel o con una acción del usuario.
BarModule {
    id: widget
    // Ventilador (nf-md-fan, U+F0210): glifo literal porque "system" repite el de Pantalla.
    // Sin Nerd Font se usa el respaldo Unicode del shell.
    icon: Icons.useNerd ? "\udb80\ude10" : Icons.glyph("system")
    tooltip: I18n.selectedLanguage === "en" ? "Thermalright screen" : "Pantalla Thermalright"
}
