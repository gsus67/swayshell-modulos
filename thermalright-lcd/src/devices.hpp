// SPDX-License-Identifier: GPL-3.0-or-later
// Table of supported Thermalright displays. Adding a model that speaks the
// same HID Type 2 protocol is one more row here (and in tlcd/devices.py, which
// a test keeps identical); the protocol code reads everything from the row.
// The layouts are drawn on a fixed 1280×480 canvas (not per model); when sent,
// the frame is turned to the panel's shape and fitted to the row's width and
// height (a panel mounted turned, SUB == turnedSub, takes height×width) with
// the same proportions, centered, black bars, never stretched. The packet
// header carries the row's width and height.
#pragma once
#include <QString>
#include <cstddef>

struct DeviceModel {
    const char *id;               // "vvvv:pppp", lowercase hexadecimal
    const char *name;             // shown in the panel and on the screen
    unsigned short vendor, product;
    int width, height;            // panel pixels as the layouts are drawn
    unsigned char panels[4];      // PM values the handshake may report (0 = unused)
    unsigned char turnedSub;      // SUB value whose panel is mounted turned by 90°
};

static constexpr DeviceModel deviceTable[] = {
    {"0416:5302", "Trofeo Vision", 0x0416, 0x5302, 1280, 480, {128, 68, 0, 0}, 2},
};
static constexpr std::size_t deviceCount = sizeof(deviceTable) / sizeof(deviceTable[0]);

inline const DeviceModel *findDevice(const QString &id) {
    for (const DeviceModel &model : deviceTable)
        if (id.compare(QLatin1String(model.id), Qt::CaseInsensitive) == 0) return &model;
    return nullptr;
}

inline bool acceptsPanel(const DeviceModel &model, int pm) {
    for (unsigned char accepted : model.panels)
        if (accepted != 0 && accepted == pm) return true;
    return false;
}
