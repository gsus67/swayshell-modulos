# SPDX-License-Identifier: GPL-3.0-or-later
"""Textos es/en del backend. El español es el texto fuente; el inglés sale de
i18n/messages.json (clave "en"). Los marcadores son %1, %2…"""

import json
import os
from pathlib import Path

CATALOG = Path(__file__).resolve().parent.parent / "i18n" / "messages.json"


def language():
    """«es» o «en» según LC_ALL, LC_MESSAGES y LANG, en ese orden."""
    value = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or "en").lower()
    return "es" if value.split(".")[0].split("@")[0].replace("-", "_").split("_")[0] == "es" else "en"


def catalog():
    try:
        with open(CATALOG, encoding="utf-8") as handle:
            english = json.load(handle).get("en", {})
    except (OSError, ValueError):
        return {}
    return english if isinstance(english, dict) else {}


def translate(source, *values):
    text = source if language() == "es" else catalog().get(source, source)
    if not isinstance(text, str):
        text = source
    for index, value in enumerate(values, 1):
        text = text.replace("%%%d" % index, str(value))
    return text


tr = translate
