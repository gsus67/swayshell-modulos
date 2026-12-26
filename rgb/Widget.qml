import QtQuick
import qs.core
import "Strings.js" as Strings

// No consulta ni arranca nada: el panel lo hace al abrirse.
BarModule {
    id: widget
    icon: Icons.glyph("palette")
    tooltip: Strings.t(I18n.selectedLanguage, "widget.open")
}
