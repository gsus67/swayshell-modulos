// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QString>

// Language chosen by the last request ("es" or "en", sent by the panel from the
// swayshell language). Empty until a request carries one; then the environment
// of the service (LC_ALL, LC_MESSAGES, LANG) decides.
inline QString &uiLanguageOverride() {
    static QString language;
    return language;
}
inline void setUiLanguage(const QString &language) {
    if(language=="es"||language=="en") uiLanguageOverride()=language;
}
inline bool uiSpanish() {
    if(!uiLanguageOverride().isEmpty()) return uiLanguageOverride()=="es";
    QString locale=qEnvironmentVariable("LC_ALL");
    if(locale.isEmpty()) locale=qEnvironmentVariable("LC_MESSAGES");
    if(locale.isEmpty()) locale=qEnvironmentVariable("LANG","en");
    return locale.toLower().startsWith("es_")||locale.toLower().startsWith("es-")||locale.toLower().section('.',0,0)=="es";
}

// The source texts are Spanish; English comes from i18n/messages.json ("en").
inline QString uiText(const char *source) {
    if(uiSpanish()) return QString::fromUtf8(source);
    static const QJsonObject english=[] {
        QFile file(":/i18n/messages.json");
        if(!file.open(QIODevice::ReadOnly)) return QJsonObject{};
        return QJsonDocument::fromJson(file.readAll()).object()["en"].toObject();
    }();
    QString key=QString::fromUtf8(source);
    return english[key].toString(key);
}
