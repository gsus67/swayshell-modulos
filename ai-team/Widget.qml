import QtQuick
import qs.core
import "core/ui/Text.js" as Words

BarModule {
    icon: Icons.glyph("terminal")
    tooltip: Words.t(I18n.selectedLanguage === "en" ? "en" : "es", "bar_hint")
    hasPanel: true
}
