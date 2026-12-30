import QtQuick
import qs.core

// No consulta ni arranca nada: todo ocurre al abrir el panel o con una acción del usuario.
BarModule {
    id: widget
    // Ventilador (nf-md-fan, U+F0210): glifo literal porque "system" repite el de Pantalla.
    icon: "\udb80\ude10"
    tooltip: I18n.selectedLanguage === "en" ? "Thermalright screen" : "Pantalla Thermalright"
}
