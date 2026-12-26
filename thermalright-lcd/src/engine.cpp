// SPDX-License-Identifier: GPL-3.0-or-later
// HID Type 2 protocol attribution: see NOTICE.md.
#include "i18n.hpp"
#include "devices.hpp"
#ifndef TLCD_VERSION
#define TLCD_VERSION "0.1.0"
#endif
#include <QGuiApplication>
#include <QBuffer>
#include <QDateTime>
#include <QElapsedTimer>
#include <QLocale>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QFont>
#include <QImage>
#include <QImageReader>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLocalServer>
#include <QLocalSocket>
#include <QLockFile>
#include <QPainter>
#include <QPainterPath>
#include <QProcess>
#include <QRegularExpression>
#include <QSaveFile>
#include <QStandardPaths>
#include <QTextStream>
#include <QTemporaryDir>
#include <QThread>
#include <QTimer>
#include <QtEndian>
#include <QUrl>
#include <libusb.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <atomic>
#include <condition_variable>
#include <functional>
#include <memory>
#include <mutex>
#include <thread>
#include "scenes.hpp"
#include "themes.hpp"

// Canvas the layouts and themes are designed on. It is NOT the panel size: the
// panel size comes from the model row (devices.hpp) and how the panel is
// mounted (wirePlan), and the frame is fitted to it in Usb::send (fitToPanel:
// same proportions, centered, black bars, never stretched). Layouts and theme
// images are always 1280×480 (480×1280 when turned 90°/270°); a model with
// another proportion shows them with bars. The canvas is NOT per model.
static constexpr int W = 1280, H = 480;
static const QStringList layouts = {"focus", "terminal", "rings", "dots", "gauges", "clock", "matrix", "swayshell", "fx", "picture"};
// Layouts with a moving background: drawn at the chosen frame rate, like the visuals.
static const QStringList animatedLayouts = {"matrix", "swayshell", "fx", "picture"};
// Frame rates offered for animations; 0 = auto (recommended), see Engine::frameRate().
static const QList<int> frameRates = {0, 4, 8, 15, 30};
static const QStringList visualIds = {"bars", "wave", "rings", "particles"};
// Audio tools of Fedora (pulseaudio-utils): absolute paths, never looked up in PATH.
static constexpr const char *kPactl = "/usr/bin/pactl", *kParec = "/usr/bin/parec";
static QString readText(const QString &path) {
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) return {};
    return QString::fromUtf8(file.readAll()).trimmed();
}
// Rough watts for what has no power sensor on a desktop. Detected parts use
// these per unit; the rest comes from the "Consumo" tab.
static const QHash<QString, double> boardWatts = {{"itx", 20}, {"matx", 25}, {"atx", 30}, {"eatx", 40}};
static const QHash<QString, double> coolerWatts = {{"air", 0}, {"pump", 5}, {"pumpRgb", 7}};
// 80 PLUS efficiency at half load (115 V); "none" counts no PSU loss.
static const QHash<QString, double> psuEfficiency = {{"none", 1}, {"80plus", .80}, {"bronze", .85}, {"silver", .88},
                                                     {"gold", .90}, {"platinum", .92}, {"titanium", .94}};
static constexpr double ddr5Watts = 4, ddr4Watts = 3, nvmeWatts = 4, ssdWatts = 2, hddWatts = 6, fanWatts = 1.5, fanRgbWatts = 1.5, stripWatts = 4;
static const QJsonObject defaultEstimate = {{"enabled", false}, {"board", "atx"}, {"fans", 3}, {"rgbFans", 0},
                                            {"cooler", "air"}, {"rgbStrips", 0}, {"psu", "none"}, {"dimms", 2}};
// Known keys with valid values; anything else falls back to the default.
static QJsonObject cleanEstimate(const QJsonObject &stored) {
    QJsonObject out = defaultEstimate;
    auto number = [&](const char *key, int low, int high) {
        if (stored[key].isDouble() && stored[key].toInt() >= low && stored[key].toInt() <= high) out[key] = stored[key].toInt();
    };
    if (stored["enabled"].isBool()) out["enabled"] = stored["enabled"];
    if (boardWatts.contains(stored["board"].toString())) out["board"] = stored["board"];
    if (coolerWatts.contains(stored["cooler"].toString())) out["cooler"] = stored["cooler"];
    if (psuEfficiency.contains(stored["psu"].toString())) out["psu"] = stored["psu"];
    number("fans", 0, 20); number("rgbFans", 0, 20); number("rgbStrips", 0, 20); number("dimms", 0, 8);
    return out;
}
static QByteArray framePacket(const QByteArray &jpeg, int width, int height) {
    QByteArray out(20, '\0');
    out.replace(0, 4, QByteArray::fromHex("dadbdcdd"));
    out[4] = 2;
    qToLittleEndian<quint16>(quint16(width), out.data() + 8);
    qToLittleEndian<quint16>(quint16(height), out.data() + 10);
    out[12] = 2;
    qToLittleEndian<quint32>(jpeg.size(), out.data() + 16);
    out += jpeg;
    out.resize(((out.size() + 511) / 512) * 512, '\0');
    return out;
}

// Where the design canvas lands on a panel of another size: the whole canvas,
// scaled by one factor (never stretched), centered; the rest stays black. Equal
// sizes (the Trofeo Vision) give the full panel.
static QRect fitRect(const QSize &source, const QSize &panel) {
    if (source.isEmpty() || panel.isEmpty()) return QRect(QPoint(0, 0), panel);
    if (source == panel) return QRect(QPoint(0, 0), panel);
    int width, height;
    if (qint64(panel.width()) * source.height() <= qint64(panel.height()) * source.width()) {
        width = panel.width();
        height = int((qint64(panel.width()) * source.height() + source.width() / 2) / source.width());
    } else {
        height = panel.height();
        width = int((qint64(panel.height()) * source.width() + source.height() / 2) / source.height());
    }
    width = std::clamp(width, 1, panel.width()); height = std::clamp(height, 1, panel.height());
    return QRect((panel.width() - width) / 2, (panel.height() - height) / 2, width, height);
}
static QImage fitToPanel(const QImage &image, const QSize &panel) {
    if (image.size() == panel) return image;
    QImage out(panel, QImage::Format_RGB32);
    out.fill(Qt::black);
    QRect target = fitRect(image.size(), panel);
    QPainter painter(&out);
    painter.setRenderHint(QPainter::SmoothPixmapTransform);
    painter.drawImage(target, image);
    painter.end();
    return out;
}

// How a rendered frame reaches the panel. Pure, so the self-test can check
// every turn on both mounting orientations without hardware. The panel size
// depends only on how the panel is MOUNTED (the SUB value the handshake
// reports, == model.turnedSub: mounted turned by 90°), never on the user's
// turn: the layout is drawn 1280×480 (turn 0/180) or 480×1280 (turn 90/270),
// and the wire angle is chosen so that the rotated image has the panel's own
// shape. Same rule as the original driver: a turned panel always gets 480×1280
// and any other 1280×480 (here: height×width and width×height of the row).
struct WirePlan { int angle; QSize panel; };
static WirePlan wirePlan(const DeviceModel &model, int sub, int orientation) {
    const bool turned = sub == model.turnedSub;
    const int angle = (((turned ? 90 : 0) - orientation) % 360 + 360) % 360;
    return {angle, turned ? QSize(model.height, model.width) : QSize(model.width, model.height)};
}
static QImage wireFrame(const QImage &image, const DeviceModel &model, int sub, int orientation) {
    const WirePlan plan = wirePlan(model, sub, orientation);
    const QImage rotated = plan.angle ? image.transformed(QTransform().rotate(plan.angle)) : image;
    return fitToPanel(rotated, plan.panel);
}

// When the engine retries the USB connection: at once when it has never tried,
// then every 5 s while the panel is not connected. Never in --offline mode, and
// the "reconnect" order makes the next tick try again without waiting.
struct ReconnectTimer {
    static constexpr qint64 intervalMs = 5000;
    qint64 last = 0;
    int attempts = 0;
    bool due(bool offline, bool connected, qint64 now) {
        if (offline || connected || now - last < intervalMs) return false;
        last = now; ++attempts;
        return true;
    }
    void reset() { last = 0; }
};
// One reconnection step: when the timer says so, `open` is called, otherwise
// never. The engine passes the real Usb::open; the self-test passes a counter.
template <typename Open>
static bool reconnectStep(ReconnectTimer &timer, bool offline, bool connected, qint64 now, Open open) {
    if (!timer.due(offline, connected, now)) return false;
    open();
    return true;
}

class Usb {
    libusb_context *context = nullptr;
    libusb_device_handle *handle = nullptr;
    int interface = 0;
    unsigned char epIn = 0x83, epOut = 0x02;
    bool interruptIn = true, interruptOut = true;
    int transfer(unsigned char ep, unsigned char *data, int size, int *sent, unsigned timeout) {
        bool interrupt = (ep & 0x80) ? interruptIn : interruptOut;
        return interrupt ? libusb_interrupt_transfer(handle, ep, data, size, sent, timeout)
                         : libusb_bulk_transfer(handle, ep, data, size, sent, timeout);
    }
    const DeviceModel &model;
    // The last failure is kept as its Spanish source text plus arguments and is
    // translated when it is asked for, so it follows the panel's language.
    QByteArray errorSource; QStringList errorArgs;
public:
    int pm = 0, sub = 0;
    int openCalls = 0;   // how many times open() ran (the self-test counts them)
    // libusb is started by the first open() that really goes to the bus, never by
    // the constructor: an engine that is offline (--offline) or only builds
    // and draws frames never starts libusb and never walks the bus.
    // Self-test only. While `realAccessForbidden` is set (--self-test sets it before
    // anything else) no Usb touches libusb: open() calls `fakeOpen` when one was
    // injected, or refuses (counted in `blockedRealOpens`, which the self-test
    // requires to stay 0). So the self-test can never open, or write to, a real
    // USB device.
    std::function<bool()> fakeOpen;
    static inline bool realAccessForbidden = false;
    static inline int blockedRealOpens = 0;
    void fail(const char *source, const QStringList &arguments = {}) { errorSource = source; errorArgs = arguments; }
    void clearError() { errorSource.clear(); errorArgs.clear(); }
    QString errorText() const {
        if (errorSource.isEmpty()) return {};
        QString text = uiText(errorSource.constData());
        for (const QString &argument : errorArgs) text = text.arg(argument);
        return text;
    }
    bool connected() const { return handle != nullptr; }
    bool libusbStarted() const { return context != nullptr; }
    explicit Usb(const DeviceModel &chosen) : model(chosen) {}
    ~Usb() { close(); if (context) libusb_exit(context); }
    void close() {
        if (handle) { libusb_release_interface(handle, interface); libusb_close(handle); }
        handle = nullptr;
    }
    bool open() {
        ++openCalls;
        close();
        if (fakeOpen) return fakeOpen();
        if (realAccessForbidden) { ++blockedRealOpens; return false; }
        if (!context && libusb_init(&context) != 0) { context = nullptr; fail("No se pudo iniciar libusb"); return false; }
        libusb_device **devices = nullptr;
        ssize_t count = libusb_get_device_list(context, &devices);
        if (count < 0) { fail(libusb_error_name(int(count))); return false; }
        int rc = LIBUSB_ERROR_NO_DEVICE;
        for (ssize_t i = 0; i < count; ++i) {
            libusb_device_descriptor descriptor{};
            libusb_get_device_descriptor(devices[i], &descriptor);
            if (descriptor.idVendor != model.vendor || descriptor.idProduct != model.product) continue;
            rc = libusb_open(devices[i], &handle);
            if (rc != 0) break;
            libusb_config_descriptor *config = nullptr;
            if (libusb_get_active_config_descriptor(devices[i], &config) == 0) {
                bool found = false;
                for (int n = 0; n < config->bNumInterfaces && !found; ++n) {
                    const auto &iface = config->interface[n];
                    for (int a = 0; a < iface.num_altsetting && !found; ++a) {
                        const auto &alt = iface.altsetting[a];
                        for (int e = 0; e < alt.bNumEndpoints; ++e) {
                            const auto &endpoint = alt.endpoint[e];
                            if (endpoint.bEndpointAddress == 0x02) {
                                interface = alt.bInterfaceNumber;
                                interruptOut = (endpoint.bmAttributes & 3) == LIBUSB_TRANSFER_TYPE_INTERRUPT;
                                for (int j = 0; j < alt.bNumEndpoints; ++j) {
                                    const auto &in = alt.endpoint[j];
                                    if (in.bEndpointAddress & 0x80) {
                                        epIn = in.bEndpointAddress;
                                        interruptIn = (in.bmAttributes & 3) == LIBUSB_TRANSFER_TYPE_INTERRUPT;
                                    }
                                }
                                found = true;
                                break;
                            }
                        }
                    }
                }
                libusb_free_config_descriptor(config);
            }
            libusb_set_auto_detach_kernel_driver(handle, 1);
            rc = libusb_claim_interface(handle, interface);
            break;
        }
        libusb_free_device_list(devices, 1);
        if (rc != 0 || !handle) {
            fail(rc == LIBUSB_ERROR_ACCESS ? "Sin permiso USB: instala la regla udev (scripts/install-udev.sh)" : libusb_error_name(rc));
            close(); return false;
        }
        QByteArray init(512, '\0'); init.replace(0, 4, QByteArray::fromHex("dadbdcdd")); init[12] = 1;
        for (int attempt = 0; attempt < 3; ++attempt) {
            int sent = 0;
            rc = transfer(epOut, reinterpret_cast<unsigned char *>(init.data()), init.size(), &sent, 1500);
            if (rc != 0) continue;
            QByteArray reply(512, '\0'); int got = 0;
            rc = transfer(epIn, reinterpret_cast<unsigned char *>(reply.data()), reply.size(), &got, 1500);
            if (rc == 0 && got >= 20 && reply.left(4) == init.left(4) && reply[12] == 1) {
                pm = static_cast<unsigned char>(reply[5]); sub = static_cast<unsigned char>(reply[4]);
                if (!acceptsPanel(model, pm)) {
                    fail("Panel PM=%1 SUB=%2 no compatible con %3", {QString::number(pm), QString::number(sub), QString::fromUtf8(model.name)});
                    close(); return false;
                }
                clearError(); return true;
            }
        }
        fail("%1 no respondió al handshake; comprueba que otro controlador no esté usándola", {QString::fromUtf8(model.name)});
        close(); return false;
    }
    bool send(const QImage &image, int orientation) {
        if (!handle) return false;
        // Rotation and panel shape come from the mounting (SUB), see wirePlan;
        // the packet header carries the model's size, as the original driver.
        QImage wire = wireFrame(image, model, sub, orientation);
        QByteArray jpeg; QBuffer buffer(&jpeg); buffer.open(QIODevice::WriteOnly);
        if (!wire.save(&buffer, "JPG", 82)) { fail("No hay codificador JPEG disponible"); return false; }
        QByteArray packet = framePacket(jpeg, model.width, model.height);
        for (int pos = 0; pos < packet.size(); pos += 512) {
            int sent = 0;
            int rc = transfer(epOut, reinterpret_cast<unsigned char *>(packet.data() + pos), 512, &sent, 1500);
            if (rc != 0 || sent != 512) {
                fail("Error de envío USB: %1", {QString::fromLatin1(libusb_error_name(rc))});
                close(); return false;
            }
        }
        return true;
    }
};

// Auto frame rate from what really moves: the share of sampled pixels that
// changed since the previous frame picks 2–30 FPS; a busy CPU caps it. The
// rate rises at once and falls one step a second, so motion is never cut short.
struct AutoRate {
    int fps = 15; qint64 since = 0;
    QString reason = QStringLiteral("movimiento medio");
    // Changed share of a 160×60 sample grid (1 when sizes differ).
    static double motion(const QImage &a, const QImage &b) {
        if (a.isNull() || b.isNull() || a.size() != b.size() || a.format() != b.format()) return 1;
        int changed = 0, total = 0;
        for (int y = 4; y < a.height(); y += 8)
            for (int x = 4; x < a.width(); x += 8, ++total) {
                QRgb p = a.pixel(x, y), q = b.pixel(x, y);
                if (std::abs(qRed(p) - qRed(q)) + std::abs(qGreen(p) - qGreen(q)) + std::abs(qBlue(p) - qBlue(q)) > 24) ++changed;
            }
        return total ? double(changed) / total : 0;
    }
    void update(double moved, double cpu, qint64 now) {
        static const int steps[] = {2, 6, 12, 20, 30};
        int target = moved > .03 ? 30 : moved > .01 ? 20 : moved > .002 ? 12 : moved > 0 ? 6 : 2;
        int cap = cpu > 85 ? 4 : cpu > 65 ? 12 : 30;
        QString why = moved > .03 ? "movimiento alto" : moved > .01 ? "movimiento medio" : moved > 0 ? "movimiento bajo" : "imagen quieta";
        if (target > cap) { target = cap; why = "CPU ocupada"; }
        if (target >= fps || cap < fps) { fps = target; since = now; reason = why; return; }
        // Falling: one step a second, never below what is needed now.
        if (now - since < 1000) return;
        int lower = target;
        for (int step : steps) if (step < fps) lower = std::max(lower, step);
        fps = lower; since = now; reason = why;
    }
};

// Encodes and sends frames on its own thread: JPEG + USB take 10–20 ms, and
// doing it on the frame clock made animation timing uneven. Only the newest
// frame waits; one that arrives while another is in flight replaces it. All
// access to the Usb object goes through `lock` (open/close/status run on the
// main thread).
class FrameSender {
public:
    explicit FrameSender(Usb &device) : usb(device), worker([this] { loop(); }) {}
    ~FrameSender() {
        { std::lock_guard<std::mutex> guard(queue); quit = true; }
        wake.notify_all(); worker.join();
    }
    void submit(const QImage &image, int orientation) {
        { std::lock_guard<std::mutex> guard(queue); pending = image; pendingOrientation = orientation; waiting = true; }
        wake.notify_one();
    }
    std::mutex lock;
    std::atomic<quint64> sent{0};
    std::atomic<double> sendMs{0};
private:
    Usb &usb;
    std::mutex queue; std::condition_variable wake;
    QImage pending; int pendingOrientation = 0; bool waiting = false, quit = false;
    std::thread worker;
    void loop() {
        for (;;) {
            QImage image; int orientation;
            {
                std::unique_lock<std::mutex> guard(queue);
                wake.wait(guard, [this] { return waiting || quit; });
                if (quit) return;
                image = pending; orientation = pendingOrientation; waiting = false; pending = QImage();
            }
            QElapsedTimer cost; cost.start();
            std::lock_guard<std::mutex> device(lock);
            if (usb.connected() && usb.send(image, orientation)) {
                ++sent;
                sendMs = sendMs * .9 + cost.nsecsElapsed() / 1e6 * .1;
            }
        }
    }
};

struct Metrics {
    struct Gpu { double watts = -1, temp = -1, busy = -1, vramUsedGiB = -1, vramTotalGiB = -1; };
    double cpu = 0, gpu = -1, cpuTemp = -1, gpuTemp = -1, ramTemp = -1, ram = 0, ramUsedGiB = 0, ramTotalGiB = 0;
    // Average core clock against the fastest core's top, and the busiest GPU's
    // video memory; -1 = not reported.
    double cpuGHz = -1, cpuMaxGHz = -1, vramUsedGiB = -1, vramTotalGiB = -1;
    // Watts; -1 = no sensor. powerSource: "psu", "battery", "components" or "".
    double cpuPower = -1, gpuPower = -1, power = -1;
    QString powerSource; bool powerPartial = false;
    // Desktop estimate: parts found in sysfs, the "Consumo" tab settings and
    // the results. estimateAvailable = no battery and no PSU sensor.
    QJsonObject estimate = defaultEstimate;
    int dimms = 0, nvmes = 0, ssds = 0, hdds = 0; QString ddr;
    bool estimateAvailable = false, powerEstimated = false;
    double ramPower = -1, extraPower = -1;
    // Where extraPower comes from, in watts, for the tab's breakdown.
    QJsonObject estimateParts;
    QString sysRoot = "/sys", procRoot = "/proc";
    quint64 previousTotal = 0, previousIdle = 0;
    // Energy counters (µJ) by path, to turn them into watts between samples.
    QHash<QString, QPair<qint64, qint64>> energy;
    // hwmon powerN_* values are in microwatts; amdgpu exposes power1_average
    // on older GPUs and power1_input on newer ones.
    static double hwmonPower(const QString &path) {
        for (const QString &kind : {"/power1_average", "/power1_input"}) {
            QString value = readText(path + kind);
            if (!value.isEmpty()) return value.toDouble() / 1e6;
        }
        return -1;
    }
    double energyPower(const QString &file, qint64 nowMs, qint64 range = 0) {
        QString value = readText(file);
        if (value.isEmpty()) { energy.remove(file); return -1; }
        bool numeric = false; qint64 microjoules = value.toLongLong(&numeric); double watts = -1;
        if (!numeric || microjoules < 0) { energy.remove(file); return -1; }
        if (energy.contains(file) && nowMs > energy[file].second) {
            qint64 delta = microjoules - energy[file].first;
            if (delta < 0 && range > 0) delta += range;
            if (delta >= 0) watts = delta / 1000.0 / double(nowMs - energy[file].second);
        }
        energy[file] = {microjoules, nowMs};
        return watts;
    }
    void sample(qint64 nowMs = QDateTime::currentMSecsSinceEpoch()) {
        auto fields = readText(procRoot + "/stat").section('\n', 0, 0).split(QRegularExpression("\\s+"), Qt::SkipEmptyParts);
        quint64 total = 0;
        for (int i = 1; i < std::min(9, int(fields.size())); ++i) total += fields[i].toULongLong();
        quint64 idle = fields.value(4).toULongLong() + fields.value(5).toULongLong();
        if (previousTotal && total > previousTotal) cpu = 100.0 * (1.0 - double(idle - previousIdle) / double(total - previousTotal));
        previousTotal = total; previousIdle = idle;
        QString memory = readText(procRoot + "/meminfo");
        QRegularExpression available("MemAvailable:\\s+(\\d+)"), memTotal("MemTotal:\\s+(\\d+)");
        double t = memTotal.match(memory).captured(1).toDouble(), a = available.match(memory).captured(1).toDouble();
        ram = t > 0 ? (t-a)*100/t : 0;
        ramTotalGiB=t/1048576.0; ramUsedGiB=(t-a)/1048576.0;
        double clockSum = 0; int clocks = 0; cpuMaxGHz = -1;
        QString cpuDir = sysRoot + "/devices/system/cpu";
        for (const QString &core : QDir(cpuDir).entryList({"cpu[0-9]*"}, QDir::Dirs)) {
            bool read = false; double khz = readText(cpuDir + "/" + core + "/cpufreq/scaling_cur_freq").toDouble(&read);
            if (read && khz > 0) { clockSum += khz; ++clocks; }
            cpuMaxGHz = std::max(cpuMaxGHz, readText(cpuDir + "/" + core + "/cpufreq/cpuinfo_max_freq").toDouble() / 1e6);
        }
        cpuGHz = clocks ? clockSum / clocks / 1e6 : -1;
        if (cpuMaxGHz <= 0) cpuMaxGHz = -1;
        cpuTemp = -1; ramTemp = -1; dimms = 0; ddr.clear();
        double psuPower = -1;
        QList<Gpu> gpus;
        QString hwmonDir = sysRoot + "/class/hwmon";
        for (const QString &name : QDir(hwmonDir).entryList(QDir::Dirs | QDir::NoDotAndDotDot)) {
            QString path = hwmonDir + "/" + name;
            QString driver = readText(path + "/name");
            if (driver == "coretemp" || driver == "k10temp") {
                double temp = readText(path + "/temp1_input").toDouble() / 1000;
                if (temp > 0) cpuTemp = std::max(cpuTemp, temp);
            }
            if (driver == "amdgpu" || driver == "nouveau" || driver == "i915" || driver == "xe") {
                Gpu reading;
                reading.watts = hwmonPower(path);
                // Intel discrete GPUs publish an energy counter instead of power.
                if (reading.watts < 0 && (driver == "i915" || driver == "xe")) reading.watts = energyPower(path + "/energy1_input", nowMs);
                for (const QString &file : {"/temp1_input", "/temp2_input"}) {
                    QString value = readText(path + file);
                    if (!value.isEmpty()) { reading.temp = value.toDouble() / 1000; break; }
                }
                QString busy = readText(path + "/device/gpu_busy_percent");
                if (!busy.isEmpty()) reading.busy = busy.toDouble();
                QString vramTotal = readText(path + "/device/mem_info_vram_total");
                if (vramTotal.toDouble() > 0) {
                    reading.vramTotalGiB = vramTotal.toDouble() / 1073741824.0;
                    reading.vramUsedGiB = readText(path + "/device/mem_info_vram_used").toDouble() / 1073741824.0;
                }
                gpus << reading;
            }
            // Corsair HXi/RMi report the real delivered power over USB.
            if (driver == "corsairpsu" && psuPower < 0) psuPower = hwmonPower(path);
            if(driver=="spd5118"||driver=="jc42") {
                ++dimms; ddr = driver == "spd5118" ? "DDR5" : "DDR4";
                QString value=readText(path+"/temp1_input");
                if(!value.isEmpty()) ramTemp=std::max(ramTemp,value.toDouble()/1000.0);
            }
        }
        // Every GPU counts towards the total; temperature and load come from
        // the one drawing the most, so they describe the same card.
        gpuPower = -1; gpuTemp = -1; gpu = -1;
        const Gpu *busiest = nullptr;
        for (const Gpu &reading : gpus) {
            if (reading.watts >= 0) gpuPower = std::max(0.0, gpuPower) + reading.watts;
            if (!busiest || reading.watts > busiest->watts) busiest = &reading;
        }
        if (busiest) { gpuTemp = busiest->temp; gpu = busiest->busy; vramUsedGiB = busiest->vramUsedGiB; vramTotalGiB = busiest->vramTotalGiB; }
        else { vramUsedGiB = -1; vramTotalGiB = -1; }
        if (gpu < 0)
            for (const QString &card : QDir(sysRoot + "/class/drm").entryList({"card*"}, QDir::Dirs)) {
                QString value = readText(sysRoot + "/class/drm/" + card + "/device/gpu_busy_percent");
                if (!value.isEmpty()) { gpu = value.toDouble(); break; }
            }
        // CPU package power: the RAPL energy counter, read as the user. Most
        // kernels make it root-only; then there is no reading and the CPU
        // shows no watts. No privileged helper is used to work around that.
        QString rapl = sysRoot + "/class/powercap/intel-rapl:0";
        cpuPower = energyPower(rapl + "/energy_uj", nowMs, readText(rapl + "/max_energy_range_uj").toLongLong());
        // A laptop battery only measures the whole system while discharging.
        double batteryPower = -1;
        QString supplyDir = sysRoot + "/class/power_supply";
        for (const QString &name : QDir(supplyDir).entryList({"BAT*"}, QDir::Dirs)) {
            QString path = supplyDir + "/" + name;
            if (readText(path + "/status") != "Discharging") continue;
            QString now = readText(path + "/power_now");
            double watts = !now.isEmpty() ? now.toDouble() / 1e6
                : readText(path + "/current_now").toDouble() * readText(path + "/voltage_now").toDouble() / 1e12;
            if (watts > 0) batteryPower = std::max(0.0, batteryPower) + watts;
        }
        // Drives: NVMe controllers, and internal SATA disks (USB ones are skipped).
        nvmes = QDir(sysRoot + "/class/nvme").entryList(QDir::Dirs | QDir::NoDotAndDotDot | QDir::System).size();
        ssds = 0; hdds = 0;
        for (const QString &disk : QDir(sysRoot + "/block").entryList({"sd*"}, QDir::Dirs | QDir::System)) {
            QString path = sysRoot + "/block/" + disk;
            if (readText(path + "/removable") == "1" || QFileInfo(path).canonicalFilePath().contains("/usb")) continue;
            ++(readText(path + "/queue/rotational") == "1" ? hdds : ssds);
        }
        estimateAvailable = psuPower <= 0 && QDir(supplyDir).entryList({"BAT*"}, QDir::Dirs | QDir::System).isEmpty();
        int modules = dimms > 0 ? dimms : estimate["dimms"].toInt();
        ramPower = estimateAvailable && (dimms > 0 || estimate["enabled"].toBool()) ? modules * (ddr == "DDR4" ? ddr4Watts : ddr5Watts) : -1;
        estimateParts = {};
        extraPower = -1;
        if (estimateAvailable) {
            estimateParts = {{"board", boardWatts.value(estimate["board"].toString())}, {"ram", std::max(0.0, ramPower)},
                             {"drives", nvmes * nvmeWatts + ssds * ssdWatts + hdds * hddWatts},
                             {"fans", estimate["fans"].toInt() * fanWatts + estimate["rgbFans"].toInt() * (fanWatts + fanRgbWatts)},
                             {"cooling", coolerWatts.value(estimate["cooler"].toString())}, {"rgb", estimate["rgbStrips"].toInt() * stripWatts}};
            extraPower = 0;
            for (const auto &part : estimateParts) extraPower += part.toDouble();
        }
        powerPartial = false; powerEstimated = false;
        if (psuPower > 0) { power = psuPower; powerSource = "psu"; }
        else if (batteryPower > 0) { power = batteryPower; powerSource = "battery"; }
        else if (cpuPower >= 0 || gpuPower >= 0) {
            power = std::max(0.0, cpuPower) + std::max(0.0, gpuPower);
            powerSource = "components"; powerPartial = cpuPower < 0 || gpuPower < 0;
            // The tab adds the rest of the PC and the PSU loss at the wall.
            if (estimateAvailable && estimate["enabled"].toBool()) {
                power = (power + extraPower) / psuEfficiency.value(estimate["psu"].toString(), 1);
                powerSource = "estimate"; powerEstimated = true;
            }
        } else { power = -1; powerSource.clear(); }
    }
    // "45", "≥45" when a component is missing, "≈45" when estimated, "—" without sensors.
    QString powerText() const {
        if (power < 0) return QString::fromUtf8("—");
        return (powerPartial ? QString::fromUtf8("≥") : powerEstimated ? QString::fromUtf8("≈") : QString()) + QString::number(qRound(power));
    }
};

struct Palette {
    QColor background = QColor("#1a1b26"), foreground = QColor("#a9b1d6"), accent = QColor("#7aa2f7"), muted = QColor("#565f89"), green = QColor("#9ece6a");
    QString name = "swayshell", font = "monospace";
    // The panel sends the swayshell theme it is showing ("palette" command);
    // the engine keeps the last one in palette.json so the screen keeps its
    // colors while the panel is closed. Nothing else is read.
    static QString clean(const QString &text) {
        QString out;
        for (QChar c : text.left(40)) if (c.isLetterOrNumber() || c == ' ' || c == '-' || c == '_' || c == '.') out += c;
        return out.trimmed();
    }
    static bool validColor(const QString &text) { return QRegularExpression("^#[0-9A-Fa-f]{6}$").match(text).hasMatch(); }
    bool apply(const QJsonObject &data) {
        for (const char *key : {"background", "foreground", "accent", "muted", "green"})
            if (!validColor(data[key].toString())) return false;
        background = QColor(data["background"].toString()); foreground = QColor(data["foreground"].toString());
        accent = QColor(data["accent"].toString()); muted = QColor(data["muted"].toString()); green = QColor(data["green"].toString());
        QString shown = clean(data["name"].toString()); name = shown.isEmpty() ? QStringLiteral("swayshell") : shown;
        QString family = clean(data["font"].toString()); font = family.isEmpty() ? QStringLiteral("monospace") : family;
        return true;
    }
    QJsonObject toJson() const {
        return {{"name", name}, {"font", font}, {"background", background.name()}, {"foreground", foreground.name()},
                {"accent", accent.name()}, {"muted", muted.name()}, {"green", green.name()}};
    }
    void load(const QString &path) {
        QFile file(path);
        if (!file.open(QIODevice::ReadOnly) || file.size() > 4096) return;
        apply(QJsonDocument::fromJson(file.readAll()).object());
    }
};

class Engine {
public:
    Usb usb;
    FrameSender sender{usb};
    Metrics metrics;
    Palette palette;
    ThemeStore customThemes;
    QJsonObject settings;
    QString stateDir, socketPath;
    QLocalServer server;
    QProcess audio;
    QByteArray samples;
    std::array<double, 32> levels{};
    double phase = 0;
    AutoRate autoRate; QImage previousFrame;
    scenes::MatrixRain rain, rainPortrait{24, 54};
    scenes::LogoScene logo;
    // Métricas FX: the metric rows assembling with the screensaver effects.
    scenes::LogoScene fx;
    // Picture FX: the user's picture as block art with the same effects.
    scenes::LogoScene picture;
    qint64 lastSample = 0, lastFrame = 0, lastAudioRetry = 0;
    ReconnectTimer reconnect;
    // Raw stderr of parec, or (audioKey) a Spanish source text plus detail that
    // is translated when the status is built, in the language of that request.
    QString audioError, audioDetail;
    QByteArray audioKey;
    QString audioErrorText() const { return audioKey.isEmpty() ? audioError : uiText(audioKey.constData()) + audioDetail; }
    void setAudioFailure(const char *source, const QString &detail = {}) { audioKey = source; audioDetail = detail; audioError.clear(); }
    void setAudioRaw(const QString &text) { audioKey.clear(); audioDetail.clear(); audioError = text; }
    quint64 framesSent = 0;
    // Real frames per second over the last second, and the average cost of
    // a frame in ms (draw; JPEG + USB), shown on the LCD and in the panel.
    double fpsNow = 0, drawMs = 0, sendMs = 0;
    quint64 fpsFrames = 0; qint64 fpsSince = 0;
    bool offline;
    const DeviceModel &model;
    // `sysRoot` and `procRoot` say where the metrics read sysfs and procfs; the
    // self-test passes empty folders so it never reads the machine's real /sys
    // (a hwmon sensor may be a USB device) or /proc.
    Engine(const DeviceModel &chosen, bool off = false, const QString &sysRoot = "/sys", const QString &procRoot = "/proc")
        : usb(chosen), offline(off), model(chosen) {
        metrics.sysRoot = sysRoot; metrics.procRoot = procRoot;
        stateDir = QStandardPaths::writableLocation(QStandardPaths::GenericStateLocation) + "/thermalright-lcd";
        QDir().mkpath(stateDir + "/previews");
        customThemes.initialize(stateDir+"/themes");
        socketPath = QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation) + "/thermalright-lcd.sock";
        settings = {{"brightness", 100}, {"orientation", 0}, {"layout", "focus"}, {"visual", ""},
                    {"overlay", true}, {"game", false}, {"followAccent", true}, {"visualHue", 225}, {"estimate", defaultEstimate}, {"fps", 0}, {"clock", "24h"}};
        QJsonDocument stored = QJsonDocument::fromJson(readText(stateDir + "/settings.json").toUtf8());
        QJsonObject existing = stored.object();
        for (auto it = existing.begin(); it != existing.end(); ++it) if (settings.contains(it.key())) settings[it.key()] = it.value();
        if (!layouts.contains(settings["layout"].toString())&&!customThemes.contains(settings["layout"].toString())) settings["layout"] = "focus";
        if (!visualIds.contains(settings["visual"].toString())) settings["visual"] = "";
        settings["brightness"] = std::clamp(settings["brightness"].toInt(100), 0, 100);
        if (!QList<int>{0, 90, 180, 270}.contains(settings["orientation"].toInt())) settings["orientation"] = 0;
        settings["estimate"] = cleanEstimate(settings["estimate"].toObject());
        if (!frameRates.contains(settings["fps"].toInt(-1))) settings["fps"] = 0;
        if (settings["clock"].toString() != "12h") settings["clock"] = "24h";
        // Optional art of the user's own for the swayshell layout: logo.txt in the state folder.
        logo.setSource(stateDir + "/logo.txt");
        // Until a picture is chosen, Picture FX shows the same built-in art.
        picture.lines = logo.lines; picture.setSource(stateDir + "/picture.txt");
        metrics.estimate = settings["estimate"].toObject();
        palette.load(stateDir + "/palette.json"); metrics.sample();
        QObject::connect(&audio, &QProcess::readyReadStandardOutput, [&] {
            samples += audio.readAllStandardOutput();
            if (samples.size() > 32768) samples = samples.right(32768);
        });
        QObject::connect(&audio, &QProcess::readyReadStandardError, [&] { setAudioRaw(QString::fromUtf8(audio.readAllStandardError()).trimmed()); });
        QObject::connect(&audio, &QProcess::errorOccurred, [&](QProcess::ProcessError error) {
            if (error == QProcess::FailedToStart) setAudioFailure("No se pudo iniciar parec: ", audio.errorString());
        });
    }
    ~Engine() { audio.kill(); audio.waitForFinished(1000); }
    void save() {
        QSaveFile file(stateDir + "/settings.json");
        if (file.open(QIODevice::WriteOnly)) { file.write(QJsonDocument(settings).toJson()); file.commit(); }
    }
    QString visual() const { return settings["visual"].toString(); }
    // Clock format chosen in Display: "24h" (13:05) or "12h" (1:05 PM).
    bool twelveHour() const { return settings["clock"].toString() == "12h"; }
    // The time, optionally without AM/PM (the large clocks draw it apart).
    QString clockText(bool suffix = true) const {
        QTime now = QTime::currentTime();
        if (!twelveHour()) return now.toString("HH:mm");
        return QString::number(now.hour() % 12 == 0 ? 12 : now.hour() % 12) + now.toString(":mm") + (suffix ? " " + clockSuffix() : QString());
    }
    QString clockSuffix() const { return QTime::currentTime().hour() < 12 ? "AM" : "PM"; }
    // "30 FPS": frames the LCD really received in the last second.
    QString fpsLabel() const { return QString::number(qRound(fpsNow)) + " FPS"; }
    bool usbConnected() { std::lock_guard<std::mutex> device(sender.lock); return usb.connected(); }
    // Reopens the USB link when it is time (see ReconnectTimer); true if it tried.
    bool pollUsb(qint64 now) {
        const bool connected = usbConnected();
        return reconnectStep(reconnect, offline, connected, now, [this] { std::lock_guard<std::mutex> device(sender.lock); usb.open(); });
    }
    QString usbError() { std::lock_guard<std::mutex> device(sender.lock); return usb.errorText(); }
    // How many times the USB link was opened and whether libusb was ever started: both
    // stay at 0/false in --offline mode (the tests read them through "status").
    QJsonObject usbCounters() { std::lock_guard<std::mutex> device(sender.lock); return {{"openCalls",usb.openCalls},{"libusbStarted",usb.libusbStarted()}}; }
    void startAudio() {
        if (visual().isEmpty() || audio.state() != QProcess::NotRunning || offline) return;
        QProcess sink;
        sink.start(kPactl, {"get-default-sink"});
        if (!sink.waitForFinished(1000) || sink.exitCode() != 0) { setAudioFailure("No se encontró la salida de audio de PulseAudio/PipeWire"); return; }
        QString target = QString::fromUtf8(sink.readAllStandardOutput()).trimmed() + ".monitor";
        setAudioRaw({}); samples.clear();
        audio.start(kParec, {"--device=" + target, "--format=float32le", "--rate=22050", "--channels=1", "--raw"});
    }
    void analyze() {
        constexpr int count = 1024;
        if (samples.size() < count * 4) { for (double &x : levels) x *= .78; return; }
        QByteArray block = samples.right(count * 4); samples.clear();
        std::array<double, count> values{};
        for (int n = 0; n < count; ++n) {
            float sample; std::memcpy(&sample, block.constData() + n * 4, 4);
            values[n] = std::isfinite(sample) ? sample * (.5 - .5*std::cos(2*M_PI*n/(count-1))) : 0;
        }
        for (int b = 0; b < 32; ++b) {
            int bin = std::clamp(int(std::pow(400.0, b/31.0)), 1, 400);
            double real = 0, imaginary = 0;
            for (int n = 0; n < count; ++n) {
                double angle = 2*M_PI*bin*n/count;
                real += values[n]*std::cos(angle); imaginary -= values[n]*std::sin(angle);
            }
            double magnitude = std::clamp(std::log1p(std::hypot(real,imaginary)*3)/5.0, 0.0, 1.0);
            levels[b] = std::max(magnitude, levels[b]*.75);
        }
    }
    static QString temperature(double value) { return value < 0 ? "—" : QString::number(qRound(value)) + "°"; }
    void text(QPainter &p, QRectF rect, const QString &value, int size, QColor color, bool bold = false, int alignment = Qt::AlignLeft | Qt::AlignVCenter) {
        QFont font(palette.font); font.setPixelSize(size); font.setBold(bold);
        p.setFont(font); p.setPen(color); p.drawText(rect, alignment, value);
    }
    // The rows every built-in layout shows: temperature as the value, then
    // load and watts (RAM: use and estimated watts). ring = load for rings.
    // gauge = temperature as a 0–1 fraction of 100 °C for the gauges layout.
    struct Field { QString label, value, detail; double ring, gauge; };
    QList<Field> fieldData() const {
        auto percent = [](double value) { return value < 0 ? QString() : QString::number(qRound(value)) + "%"; };
        auto watts = [](double value) { return value < 0 ? QString() : QString::number(qRound(value)) + " W"; };
        auto join = [](QStringList parts) { parts.removeAll(QString()); return parts.join(QString::fromUtf8("  ·  ")); };
        // Without a RAM sensor its use takes the value slot.
        bool ramSensor = metrics.ramTemp >= 0;
        return {
            {"CPU", temperature(metrics.cpuTemp), join({percent(metrics.cpu), watts(metrics.cpuPower)}), metrics.cpu, metrics.cpuTemp / 100},
            {"GPU", temperature(metrics.gpuTemp), join({percent(metrics.gpu), watts(metrics.gpuPower)}), std::max(0., metrics.gpu), metrics.gpuTemp / 100},
            {"RAM", ramSensor ? temperature(metrics.ramTemp) : percent(metrics.ram),
                // Estimated module watts; without them, GiB in use so the row is never empty.
                join({ramSensor ? percent(metrics.ram) : QString(), metrics.ramPower >= 0 ? QString::fromUtf8("≈") + watts(metrics.ramPower)
                      : QString("%1 GiB").arg(metrics.ramUsedGiB,0,'f',1)}), metrics.ram, (ramSensor ? metrics.ramTemp : metrics.ram) / 100}};
    }
    // Clock and memory in one line: "CPU 3.4 / 4.4 GHz", "GPU 1.0 / 16.0 GiB",
    // "RAM 4.1 / 31.2 GiB"; missing readings are left out.
    QStringList summary() const {
        auto pair = [](const QString &name, double used, double total, const QString &unit) {
            return used < 0 || total <= 0 ? QString() : QString("%1 %2 / %3 %4").arg(name).arg(used,0,'f',1).arg(total,0,'f',1).arg(unit);
        };
        QStringList parts = {pair("CPU", metrics.cpuGHz, metrics.cpuMaxGHz, "GHz"), pair("GPU", metrics.vramUsedGiB, metrics.vramTotalGiB, "GiB"),
                             pair("RAM", metrics.ramUsedGiB, metrics.ramTotalGiB, "GiB")};
        parts.removeAll(QString());
        return parts;
    }
    // Métricas FX text: fixed-width rows so columns line up while effects run.
    QStringList fxRows() const {
        QStringList rows;
        for (const Field &field : fieldData()) {
            QStringList parts = field.detail.split(QString::fromUtf8("  ·  "));
            rows << QString("%1 %2 %3 %4").arg(field.label, -3).arg(field.value, 4).arg(parts.value(0), 4).arg(parts.value(1), 6);
        }
        return rows;
    }
    // Total watts and date for the header, next to the time.
    QString headerInfo() const {
        QString date = QLocale::system().toString(QDate::currentDate(), "dd MMM yyyy");
        return metrics.power < 0 ? date : metrics.powerText() + " W  ·  " + date;
    }
    QImage render(const QString &layout, const QString &audioVisual, bool preview = false) {
        int orientation = preview ? 0 : settings["orientation"].toInt();
        bool portrait = orientation == 90 || orientation == 270;
        QImage image(portrait ? H : W, portrait ? W : H, QImage::Format_RGB32);
        image.fill(palette.background);
        QPainter painter(&image); painter.setRenderHint(QPainter::Antialiasing);
        // Draw on a fixed design coordinate system; portrait stays readable
        // using a stacked layout before wire rotation.
        if (audioVisual.isEmpty()&&customThemes.contains(layout)) {
            CustomTheme theme=customThemes.get(layout);
            auto color=[&](QString role) {
                if(role=="background") return palette.background;
                if(role=="foreground") return palette.foreground;
                if(role=="accent") return palette.accent;
                if(role=="muted") return palette.muted;
                if(role=="green") return palette.green;
                return QColor(role);
            };
            painter.fillRect(image.rect(),color(theme.spec["backgroundColor"].toString("background")));
            painter.scale(image.width()/double(W),image.height()/double(H));
            if(!theme.backgroundPath.isEmpty()) painter.drawImage(QRect(0,0,W,H),QImage(theme.backgroundPath));
            const QMap<QString,QString> tokens={
                {"cpu_temp",metrics.cpuTemp<0?"—":QString::number(qRound(metrics.cpuTemp))},
                {"gpu_temp",metrics.gpuTemp<0?"—":QString::number(qRound(metrics.gpuTemp))},
                {"cpu_load",QString::number(qRound(metrics.cpu))},
                {"gpu_load",metrics.gpu<0?"—":QString::number(qRound(metrics.gpu))},
                {"ram",QString::number(qRound(metrics.ram))},
                {"ram_temp",metrics.ramTemp<0?"—":QString::number(qRound(metrics.ramTemp))},
                {"cpu_power",metrics.cpuPower<0?"—":QString::number(qRound(metrics.cpuPower))},
                {"gpu_power",metrics.gpuPower<0?"—":QString::number(qRound(metrics.gpuPower))},
                {"power",metrics.powerText()},
                {"time",clockText()},
                {"date",QLocale::system().toString(QDate::currentDate(),"dd MMM yyyy")},{"theme",palette.name}};
            for(auto item:theme.spec["elements"].toArray()) {
                QJsonObject e=item.toObject(); QString value=e["text"].toString();
                for(auto it=tokens.begin();it!=tokens.end();++it) value.replace("{"+it.key()+"}",it.value());
                int align=Qt::AlignVCenter;
                QString horizontal=e["align"].toString("left");
                align|=horizontal=="center"?Qt::AlignHCenter:(horizontal=="right"?Qt::AlignRight:Qt::AlignLeft);
                text(painter,{e["x"].toDouble(),e["y"].toDouble(),e["width"].toDouble(),e["height"].toDouble()},value,e["fontSize"].toInt(),color(e["color"].toString("foreground")),e["bold"].toBool(),align);
            }
            painter.resetTransform();
        } else if (portrait) {
            renderPortrait(painter, image, layout, preview);
        } else if (!audioVisual.isEmpty()) {
            QColor accent = settings["followAccent"].toBool() ? palette.accent : QColor::fromHsv(settings["visualHue"].toInt(), 170, 240);
            double power = *std::max_element(levels.begin(), levels.end());
            painter.setPen(Qt::NoPen);
            if (audioVisual == "bars") {
                for (int i = 0; i < 32; ++i) {
                    double height = 8 + levels[i]*300;
                    QColor c = accent; c.setAlphaF(.4+.6*i/31.0); painter.setBrush(c);
                    painter.drawRoundedRect(QRectF(40+i*37.5, 395-height, 25, height), 5, 5);
                }
            } else if (audioVisual == "wave") {
                QPainterPath line;
                for (int x = 0; x <= 1200; x += 5) {
                    int band = std::min(31, x*32/1201);
                    double y = 240+std::sin(x*.018+phase*3)*levels[band]*150;
                    if (x == 0) line.moveTo(40+x,y); else line.lineTo(40+x,y);
                }
                painter.setPen(QPen(accent, 6)); painter.drawPath(line);
            } else if (audioVisual == "rings") {
                painter.setBrush(Qt::NoBrush);
                for (int r = 0; r < 7; ++r) {
                    double radius = 50+r*20+levels[r*4]*40;
                    QColor c = accent; c.setAlphaF(1-r*.12);
                    painter.setPen(QPen(c, 4+levels[r*4]*8));
                    painter.drawEllipse(QPointF(640,240),radius,radius);
                }
            } else if (audioVisual == "particles") {
                for (int i = 0; i < 90; ++i) {
                    double angle = i*2.39996+phase*.2;
                    double radius = 25+(i%30)*8+levels[i%32]*85;
                    QColor c = accent; c.setAlphaF(.3+.7*((i%13)/12.0)); painter.setBrush(c);
                    painter.drawEllipse(QPointF(640+std::cos(angle)*radius*2,240+std::sin(angle)*radius*.65),3+power*8,3+power*8);
                }
            }
            if (settings["overlay"].toBool()) {
                text(painter,{40,15,850,50},"CPU "+temperature(metrics.cpuTemp)+"   GPU "+temperature(metrics.gpuTemp)+"   RAM "+QString::number(qRound(metrics.ram))+"%"+(metrics.power<0?QString():"   "+metrics.powerText()+" W"),25,palette.foreground);
                text(painter,{930,15,310,50},clockText(),30,palette.foreground,true,Qt::AlignRight|Qt::AlignVCenter);
                text(painter,{40,410,1200,45},audioVisual.toUpper()+" / "+palette.name,20,palette.muted);
                text(painter,{1000,410,240,45},fpsLabel(),16,palette.muted,false,Qt::AlignRight|Qt::AlignVCenter);
            }
        } else {
            const QList<Field> data = fieldData();
            int count = data.size();
            // Animated backgrounds first; translucent bands keep the data readable.
            QColor band = palette.background; band.setAlphaF(0.86);
            if (layout == "matrix") {
                image.fill(palette.background.darker(160));
                rain.draw(painter, palette.font, palette.foreground, palette.green);
                painter.fillRect(QRectF(0,0,W,82), band); painter.fillRect(QRectF(0,405,W,75), band);
            } else if (layout == "swayshell" || layout == "picture" || layout == "fx") {
                drawScene(painter, layout, layout == "swayshell" ? QRectF(40,88,1200,250) : layout == "picture" ? QRectF(0,0,W,H) : QRectF(40,88,1200,300), preview);
                if (layout == "picture") { painter.fillRect(QRectF(0,0,W,82), band); painter.fillRect(QRectF(0,335,W,145), band); }
            }
            text(painter, {38,20,800,50}, QString(model.name).toUpper() + " / " + palette.name.toUpper(), 24, palette.accent, true);
            // The time leads the header, with the PC total and the date beside it;
            // Clock shows the time large instead.
            // 12 h ("1:05 PM") is wider, so the total and date move left of it.
            double infoWidth = layout == "clock" ? 780.0 : twelveHour() ? 510.0 : 620.0;
            text(painter, {460,20,infoWidth,50}, headerInfo(), 22, palette.muted, false, Qt::AlignRight|Qt::AlignVCenter);
            if (layout != "clock") text(painter, {990,12,250,62}, clockText(), 40, palette.foreground, true, Qt::AlignRight|Qt::AlignVCenter);
            if (layout == "terminal") {
                text(painter,{40,85,1200,55},"> thermalright-lcd --status",28,palette.green);
                for (int i=0;i<count;++i) {
                    double y = 155.+i*80;
                    text(painter,{55,y,200,60},data[i].label.toLower(),28,palette.accent);
                    text(painter,{300,y,350,60},data[i].value,40,palette.foreground,true);
                    text(painter,{690,y,530,60},data[i].detail,24,palette.muted);
                }
            } else if (layout == "matrix") {
                // A card over the rain with the same rows as Terminal.
                QPainterPath card; card.addRoundedRect(QRectF(290,112,700,262),14,14);
                painter.fillPath(card, band); painter.setPen(QPen(palette.green,2)); painter.drawPath(card);
                for (int i=0;i<count;++i) {
                    double y = 132.+i*76;
                    text(painter,{330,y,150,60},data[i].label,28,palette.green,true);
                    text(painter,{480,y,200,60},data[i].value,40,palette.foreground,true);
                    text(painter,{680,y,290,60},data[i].detail,22,palette.muted);
                }
            } else if (layout == "swayshell" || layout == "picture") {
                QStringList parts;
                for (const Field &field : data) parts << field.label + "  " + field.value + (field.detail.isEmpty() ? QString() : "  " + field.detail);
                text(painter,{40,345,1200,50},parts.join(QString::fromUtf8("     ·     ")),22,palette.foreground,false,Qt::AlignCenter);
            } else if (layout == "fx") {
                // The rows are the animated art itself (drawn above).
            } else if (layout == "clock") {
                text(painter,{40,62,1200,220},clockText(false),190,palette.foreground,true,Qt::AlignCenter);
                if (twelveHour()) {
                    // AM/PM right after the digits, on their baseline side.
                    QFont big(palette.font); big.setPixelSize(190); big.setBold(true);
                    double right = 640 + QFontMetricsF(big).horizontalAdvance(clockText(false)) / 2;
                    text(painter,{right+14,190,200,60},clockSuffix(),40,palette.muted,true,Qt::AlignLeft|Qt::AlignVCenter);
                }
                text(painter,{40,272,1200,40},QLocale::system().toString(QDate::currentDate(),"dddd d MMMM").toUpper(),24,palette.muted,false,Qt::AlignCenter);
                for (int i=0;i<count;++i) {
                    double x = 40+i*1240.0/count;
                    painter.setPen(QPen(palette.accent,3)); painter.drawLine(QPointF(x,332),QPointF(x+360,332));
                    text(painter,{x,342,80,50},data[i].label,22,palette.accent,true);
                    text(painter,{x+80,342,110,50},data[i].value,30,palette.foreground,true);
                    text(painter,{x+190,342,200,50},data[i].detail,18,palette.muted);
                }
            } else if (layout == "gauges") {
                for (int i=0;i<count;++i) {
                    double cx = 40+i*1240.0/count+206, cy = 312, radius = 128;
                    QRectF arc(cx-radius,cy-radius,2*radius,2*radius);
                    // Half-dial of 0–100 °C with a tick every 10 °C.
                    painter.setPen(QPen(palette.muted,1.5));
                    for (int tick=0;tick<=10;++tick) {
                        double angle = M_PI*(1-tick/10.0);
                        painter.drawLine(QPointF(cx+std::cos(angle)*(radius+14),cy-std::sin(angle)*(radius+14)),QPointF(cx+std::cos(angle)*(radius+22),cy-std::sin(angle)*(radius+22)));
                    }
                    painter.setPen(QPen(palette.muted,14,Qt::SolidLine,Qt::FlatCap)); painter.setBrush(Qt::NoBrush); painter.drawArc(arc,180*16,-180*16);
                    painter.setPen(QPen(palette.accent,14,Qt::SolidLine,Qt::FlatCap)); painter.drawArc(arc,180*16,-int(std::clamp(data[i].gauge,0.0,1.0)*180*16));
                    text(painter,{cx-150,96,300,40},data[i].label,24,palette.accent,true,Qt::AlignCenter);
                    text(painter,{cx-120,228,240,80},data[i].value,60,palette.foreground,true,Qt::AlignCenter);
                    text(painter,{cx-190,326,380,40},data[i].detail,20,palette.muted,false,Qt::AlignCenter);
                }
            } else for (int i=0;i<count;++i) {
                double column = 1240.0 / count, x = 40+i*column;
                if (layout == "rings") {
                    painter.setPen(QPen(palette.muted,9)); painter.setBrush(Qt::NoBrush); painter.drawEllipse(QPointF(x+135,240),105,105);
                    painter.setPen(QPen(palette.accent,9)); painter.drawArc(QRectF(x+30,135,210,210),90*16,-int(data[i].ring*3.6*16));
                    text(painter,{x,190,270,100},data[i].value,55,palette.foreground,true,Qt::AlignCenter);
                } else if (layout == "dots") {
                    QImage mask(280,120,QImage::Format_ARGB32); mask.fill(Qt::transparent);
                    QPainter mp(&mask); QFont font(palette.font); font.setPixelSize(83); font.setBold(true); mp.setFont(font); mp.setPen(Qt::white); mp.drawText(mask.rect(),Qt::AlignCenter,data[i].value); mp.end();
                    painter.setPen(Qt::NoPen); painter.setBrush(palette.foreground);
                    for (int yy=0;yy<120;yy+=5) for(int xx=0;xx<280;xx+=5)
                        if(qAlpha(mask.pixel(xx,yy))>80) painter.drawEllipse(QPointF(x+xx,185+yy),1.9,1.9);
                } else text(painter,{x,170,280,140},data[i].value,88,palette.foreground,true);
                text(painter,{x,90,280,50},data[i].label,24,palette.accent,true);
                text(painter,{x,350,380,50},data[i].detail,20,palette.muted);
                if (layout != "rings") { painter.setPen(QPen(palette.accent,3)); painter.drawLine(QPointF(x,330),QPointF(x+260,330)); }
            }
            QString version = QStringLiteral(TLCD_VERSION);
            // Footer: clocks and memory together, the module version on the right.
            text(painter,{40,415,1000,45},summary().join(QString::fromUtf8("   ·   ")),20,palette.foreground);
            // Discreet corner: the real frame rate, then the plugin version.
            text(painter,{1000,415,240,45},fpsLabel()+(version.isEmpty()?QString():"  ·  v"+version),16,palette.muted,false,Qt::AlignRight|Qt::AlignVCenter);
        }
        if (!preview && settings["brightness"].toInt()<100)
            painter.fillRect(image.rect(),QColor(0,0,0,qRound(255*(1-settings["brightness"].toInt()/100.0))));
        return image;
    }
    // swayshell, Métricas FX and Picture FX art, drawn by the built-in effects.
    void drawScene(QPainter &painter, const QString &layout, const QRectF &area, bool preview) {
        scenes::LogoScene &scene = layout == "swayshell" ? logo : layout == "picture" ? picture : fx;
        if (layout == "fx") fx.setText(fxRows());
        scene.draw(painter, area, palette.font, palette.foreground, palette.accent, palette.muted, preview);
    }
    // A value drawn with dots (the Dots layout).
    void dottedText(QPainter &painter, const QRectF &box, const QString &value, int size, const QColor &color) {
        QImage mask(int(box.width()), int(box.height()), QImage::Format_ARGB32); mask.fill(Qt::transparent);
        QPainter mp(&mask); QFont font(palette.font); font.setPixelSize(size); font.setBold(true); mp.setFont(font); mp.setPen(Qt::white);
        mp.drawText(mask.rect(), Qt::AlignCenter, value); mp.end();
        painter.setPen(Qt::NoPen); painter.setBrush(color);
        for (int yy = 0; yy < mask.height(); yy += 5) for (int xx = 0; xx < mask.width(); xx += 5)
            if (qAlpha(mask.pixel(xx, yy)) > 80) painter.drawEllipse(QPointF(box.x() + xx, box.y() + yy), 1.9, 1.9);
    }
    // Portrait (90°/270°): each layout redrawn for the 480×1280 screen.
    void renderPortrait(QPainter &painter, QImage &image, const QString &layout, bool preview) {
        const double width = H, height = W;
        const QList<Field> data = fieldData();
        QColor band = palette.background; band.setAlphaF(0.86);
        // Full-screen backgrounds first, with bands that keep the text readable.
        if (layout == "matrix") {
            image.fill(palette.background.darker(160));
            rainPortrait.draw(painter, palette.font, palette.foreground, palette.green);
            painter.fillRect(QRectF(0,0,width,140), band); painter.fillRect(QRectF(0,1100,width,180), band);
        } else if (layout == "picture") {
            drawScene(painter, layout, {0,0,width,height}, preview);
            painter.fillRect(QRectF(0,0,width,140), band); painter.fillRect(QRectF(0,960,width,320), band);
        }
        text(painter, {30,25,420,60}, QString(model.name).section(' ', 0, 0).toUpper(), 34, palette.accent, true);
        if (layout != "clock") text(painter, {30,25,420,60}, clockText(), 34, palette.foreground, true, Qt::AlignRight|Qt::AlignVCenter);
        text(painter, {30,85,420,40}, palette.name + "  ·  " + headerInfo(), 20, palette.muted);
        // Three stacked slots for the CPU/GPU/RAM rows.
        auto slotTop = [](int i) { return 160.0 + i * 310; };
        if (layout == "terminal") {
            text(painter, {30,150,420,50}, "> thermalright-lcd --status", 24, palette.green);
            for (int i = 0; i < data.size(); ++i) {
                double y = 240 + i * 280;
                text(painter, {40,y,400,45}, data[i].label.toLower(), 30, palette.accent);
                text(painter, {40,y+45,400,110}, data[i].value, 84, palette.foreground, true);
                text(painter, {40,y+160,400,40}, data[i].detail, 24, palette.muted);
            }
        } else if (layout == "rings") {
            for (int i = 0; i < data.size(); ++i) {
                double top = slotTop(i), cy = top + 160;
                text(painter, {30,top,420,40}, data[i].label, 26, palette.accent, true, Qt::AlignCenter);
                painter.setPen(QPen(palette.muted,10)); painter.setBrush(Qt::NoBrush); painter.drawEllipse(QPointF(240,cy),105,105);
                painter.setPen(QPen(palette.accent,10)); painter.drawArc(QRectF(135,cy-105,210,210),90*16,-int(data[i].ring*3.6*16));
                text(painter, {90,cy-50,300,100}, data[i].value, 58, palette.foreground, true, Qt::AlignCenter);
                text(painter, {30,cy+112,420,34}, data[i].detail, 20, palette.muted, false, Qt::AlignCenter);
            }
        } else if (layout == "gauges") {
            for (int i = 0; i < data.size(); ++i) {
                double top = slotTop(i), cx = 240, cy = top + 215, radius = 150;
                text(painter, {30,top,420,40}, data[i].label, 26, palette.accent, true, Qt::AlignCenter);
                painter.setPen(QPen(palette.muted,1.5));
                for (int tick = 0; tick <= 10; ++tick) {
                    double angle = M_PI*(1-tick/10.0);
                    painter.drawLine(QPointF(cx+std::cos(angle)*(radius+14),cy-std::sin(angle)*(radius+14)),QPointF(cx+std::cos(angle)*(radius+22),cy-std::sin(angle)*(radius+22)));
                }
                QRectF arc(cx-radius,cy-radius,2*radius,2*radius);
                painter.setPen(QPen(palette.muted,16,Qt::SolidLine,Qt::FlatCap)); painter.setBrush(Qt::NoBrush); painter.drawArc(arc,180*16,-180*16);
                painter.setPen(QPen(palette.accent,16,Qt::SolidLine,Qt::FlatCap)); painter.drawArc(arc,180*16,-int(std::clamp(data[i].gauge,0.0,1.0)*180*16));
                text(painter, {cx-130,cy-95,260,85}, data[i].value, 64, palette.foreground, true, Qt::AlignCenter);
                text(painter, {30,cy+12,420,36}, data[i].detail, 20, palette.muted, false, Qt::AlignCenter);
            }
        } else if (layout == "clock") {
            text(painter, {0,150,width,190}, clockText(false), 126, palette.foreground, true, Qt::AlignCenter);
            if (twelveHour()) text(painter, {0,300,width,40}, clockSuffix(), 26, palette.muted, true, Qt::AlignCenter);
            text(painter, {0,340,width,40}, QLocale::system().toString(QDate::currentDate(),"dddd d MMMM").toUpper(), 22, palette.muted, false, Qt::AlignCenter);
            for (int i = 0; i < data.size(); ++i) {
                double y = 440 + i * 210;
                painter.setPen(QPen(palette.accent,3)); painter.drawLine(QPointF(40,y),QPointF(440,y));
                text(painter, {40,y+15,400,40}, data[i].label, 26, palette.accent, true);
                text(painter, {40,y+55,400,90}, data[i].value, 72, palette.foreground, true);
                text(painter, {40,y+148,400,36}, data[i].detail, 20, palette.muted);
            }
        } else if (layout == "matrix") {
            QPainterPath card; card.addRoundedRect(QRectF(30,200,420,840),18,18);
            painter.fillPath(card, band); painter.setPen(QPen(palette.green,2)); painter.drawPath(card);
            for (int i = 0; i < data.size(); ++i) {
                double y = 240 + i * 270;
                text(painter, {70,y,340,45}, data[i].label, 30, palette.green, true);
                text(painter, {70,y+45,340,110}, data[i].value, 84, palette.foreground, true);
                text(painter, {70,y+160,340,40}, data[i].detail, 22, palette.muted);
            }
        } else if (layout == "swayshell" || layout == "fx") {
            // The art on top; Métricas FX is the rows themselves.
            bool artLayout = layout == "swayshell";
            drawScene(painter, layout, artLayout ? QRectF(20,150,440,300) : QRectF(20,170,440,880), preview);
            if (artLayout)
                for (int i = 0; i < data.size(); ++i) {
                    double y = 500 + i * 190;
                    text(painter, {40,y,400,40}, data[i].label, 26, palette.accent, true);
                    text(painter, {40,y+40,400,90}, data[i].value, 72, palette.foreground, true);
                    text(painter, {40,y+132,400,36}, data[i].detail, 20, palette.muted);
                }
        } else if (layout == "picture") {
            for (int i = 0; i < data.size(); ++i)
                text(painter, {30,980.+i*42,420,40}, data[i].label + "  " + data[i].value + "  " + data[i].detail, 22, palette.foreground);
        } else {
            // Focus and Dots.
            for (int i = 0; i < data.size(); ++i) {
                double y = slotTop(i);
                text(painter, {30,y,420,45}, data[i].label, 27, palette.accent);
                if (layout == "dots") dottedText(painter, {30,y+50,420,130}, data[i].value, 100, palette.foreground);
                else text(painter, {30,y+45,420,140}, data[i].value, 92, palette.foreground, true);
                if (layout != "rings") { painter.setPen(QPen(palette.accent,3)); painter.drawLine(QPointF(30,y+195),QPointF(420,y+195)); }
                text(painter, {30,y+205,420,40}, data[i].detail, 20, palette.muted);
            }
        }
        const QStringList lines = summary();
        for (int i = 0; i < lines.size(); ++i) text(painter, {30,1130.+i*36,420,34}, lines[i], 20, layout == "matrix" || layout == "picture" ? palette.foreground : palette.muted);
        text(painter, {30,1238,420,34}, fpsLabel() + "  ·  v" + QStringLiteral(TLCD_VERSION), 15, palette.muted, false, Qt::AlignRight|Qt::AlignVCenter);
    }
    // id must be a built-in layout or a stored custom theme (callers check).
    void preview(const QString &id) { render(id, "", true).scaled(640,240,Qt::IgnoreAspectRatio,Qt::SmoothTransformation).save(stateDir+"/previews/"+id+".png"); }
    void previews() {
        for (const QString &layout : layouts) preview(layout);
        for(const auto &theme:customThemes.all()) preview(theme.id);
    }
    QJsonObject status() {
        QSaveFile liveFile(stateDir+"/live.png");
        if(liveFile.open(QIODevice::WriteOnly)) {
            if(render(settings["layout"].toString(),settings["game"].toBool()&&metrics.cpu>75?QString():visual(),true).scaled(640,240,Qt::IgnoreAspectRatio,Qt::SmoothTransformation).save(&liveFile,"PNG")) liveFile.commit();
            else liveFile.cancelWriting();
        }
        QJsonArray themes, visuals;
        const QStringList names = {"Focus", "Terminal", "Rings", "Dots", "Gauges", "Clock", "Matrix", "swayshell", uiText("Métricas FX"), "Picture FX"};
        for(int i=0;i<layouts.size();++i) themes.append(QJsonObject{{"name",names[i]},{"path",layouts[i]},{"custom",false}, {"preview",QUrl::fromLocalFile(stateDir+"/previews/"+layouts[i]+".png").toString()}});
        for(const auto &theme:customThemes.all()) themes.append(QJsonObject{{"name",theme.name},{"path",theme.id},{"custom",true},{"preview",QUrl::fromLocalFile(stateDir+"/previews/"+theme.id+".png").toString()}});
        const QMap<QString,QString> visualNames={{"bars",uiText("Barras")},{"wave",uiText("Onda")},{"rings",uiText("Anillos")},{"particles",uiText("Partículas")}};
        for(const QString &id:visualIds) visuals.append(QJsonObject{{"id",id},{"title",visualNames[id]},{"presets",QJsonArray{}}});
        QJsonObject state{{"brightness",settings["brightness"]},{"orientation",settings["orientation"]},
            {"current_theme",settings["layout"]},{"overlay_enabled",settings["overlay"]},{"game_enabled",settings["game"]},{"estimate",settings["estimate"]},{"fps",settings["fps"]},{"clock",settings["clock"]}};
        return {{"ok",true},{"key",model.id},{"device",model.name},{"version",TLCD_VERSION},{"usbPresent",usbConnected()}, {"usb",usbCounters()}, {"deviceError",usbError()},
            {"state",state},{"themes",themes},{"visuals",visuals},{"playing",visual()}, {"resolution",QString("%1 × %2").arg(model.width).arg(model.height)},
            {"followAccent",settings["followAccent"]},{"preset",""},{"audioError",audioErrorText()},{"framesSent",qint64(framesSent)},{"fpsNow",qRound(fpsNow)},{"autoReason",settings["fps"].toInt()==0?autoRate.reason:QString()},{"drawMs",qRound(drawMs*10)/10.0},{"sendMs",qRound(sendMs*10)/10.0},
            {"livePreview",QUrl::fromLocalFile(stateDir+"/live.png").toString()},{"previewRevision",QString::number(QDateTime::currentMSecsSinceEpoch())},
            {"palette",QJsonObject{{"name",palette.name},{"accent",palette.accent.name()}}},
            {"metrics",QJsonObject{{"cpu",metrics.cpu},{"gpu",metrics.gpu},{"cpuTemp",metrics.cpuTemp},{"gpuTemp",metrics.gpuTemp},{"ramTemp",metrics.ramTemp},{"ram",metrics.ram},{"ramUsedGiB",metrics.ramUsedGiB},{"ramTotalGiB",metrics.ramTotalGiB},{"cpuGHz",metrics.cpuGHz},{"cpuMaxGHz",metrics.cpuMaxGHz},{"vramUsedGiB",metrics.vramUsedGiB},{"vramTotalGiB",metrics.vramTotalGiB},{"cpuPower",metrics.cpuPower},{"gpuPower",metrics.gpuPower},{"power",metrics.power},{"powerSource",metrics.powerSource},{"powerPartial",metrics.powerPartial},
                {"powerEstimated",metrics.powerEstimated},{"estimateAvailable",metrics.estimateAvailable},{"ramPower",metrics.ramPower},{"extraPower",metrics.extraPower},{"estimateParts",metrics.estimateParts},
                {"detected",QJsonObject{{"dimms",metrics.dimms},{"ddr",metrics.ddr},{"nvme",metrics.nvmes},{"ssd",metrics.ssds},{"hdd",metrics.hdds}}}}}};
    }
    QJsonObject command(const QJsonObject &request) {
        // The panel sends its language with every request; messages follow it.
        setUiLanguage(request["lang"].toString());
        QString op=request["command"].toString(); QJsonArray args=request["args"].toArray();
        QString value=args.isEmpty()?QString():args[0].toString();
        auto invalid=[] { return QJsonObject{{"ok",false},{"message",uiText("Acción o valor no válido")}}; };
        // status <theme>: also redraw that theme's preview, so the one open in
        // the panel shows live values like the LCD.
        if(op=="status") {
            if(!value.isEmpty()) { if(!layouts.contains(value)&&!customThemes.contains(value)) return invalid(); preview(value); }
            return status();
        }
        if(op=="import-theme"&&args.size()==1) {
            auto result=customThemes.importFile(value);
            if(result["ok"].toBool()) previews();
            return result;
        }
        if(op=="remove-theme"&&args.size()==1) {
            if(!customThemes.remove(value)) return invalid();
            QFile::remove(stateDir+"/previews/"+value+".png");
            if(settings["layout"].toString()==value) { settings["layout"]="focus"; lastFrame=0; }
            save(); return {{"ok",true},{"message",uiText("Tema eliminado de la biblioteca.")}};
        }
        if(op=="brightness") {
            bool ok; int n=value.toInt(&ok); if(!ok||n<0||n>100) return invalid(); settings["brightness"]=n;
        } else if(op=="orientation") {
            bool ok; int n=value.toInt(&ok); if(!ok||!QList<int>{0,90,180,270}.contains(n)) return invalid(); settings["orientation"]=n;
        } else if(op=="theme") {
            if(!layouts.contains(value)&&!customThemes.contains(value)) return invalid();
            settings["layout"]=value; settings["visual"]="";
        } else if(op=="visual") {
            if(value!="off"&&!visualIds.contains(value)) return invalid();
            settings["visual"]=value=="off"?QString():value;
        } else if(op=="overlay"||op=="game"||op=="follow-accent") {
            if(value!="on"&&value!="off") return invalid();
            settings[op=="follow-accent"?"followAccent":op]=value=="on";
        } else if(op=="estimate"&&args.size()==2) {
            // estimate <key> <value>: on/off, a known choice or a number in range.
            QString key=value, text=args[1].toString(); QJsonObject next=settings["estimate"].toObject();
            if(key=="enabled") { if(text!="on"&&text!="off") return invalid(); next[key]=text=="on"; }
            else if(key=="board"||key=="cooler"||key=="psu") next[key]=text;
            else if(QStringList{"fans","rgbFans","rgbStrips","dimms"}.contains(key)) { bool ok; int n=text.toInt(&ok); if(!ok) return invalid(); next[key]=n; }
            else return invalid();
            if(cleanEstimate(next)!=next) return invalid();
            settings["estimate"]=next; metrics.estimate=next; metrics.sample();
        } else if(op=="clock") {
            if(value!="24h"&&value!="12h") return invalid(); settings["clock"]=value;
        } else if(op=="fps") {
            bool ok; int n=value=="auto"?0:value.toInt(&ok); if(value=="auto") ok=true;
            if(!ok||!frameRates.contains(n)) return invalid(); settings["fps"]=n;
        } else if(op=="picture"&&args.size()==1) {
            // Only the converted block art is kept, never a copy of the picture.
            QString error=pictureFrom(value); if(!error.isEmpty()) return {{"ok",false},{"message",error}};
            settings["layout"]="picture"; settings["visual"]=""; previews();
        } else if(op=="palette"&&args.size()==1) {
            // The panel sends the swayshell colors as JSON; keep them for the screen.
            QJsonObject data=QJsonDocument::fromJson(value.toUtf8()).object();
            if(!palette.apply(data)) return invalid();
            QSaveFile file(stateDir+"/palette.json");
            if(file.open(QIODevice::WriteOnly)) { file.write(QJsonDocument(palette.toJson()).toJson()); file.commit(); }
            settings["visualHue"]=qRound(palette.accent.hsvHueF()*359);
            previews();
        } else if(op=="reconnect") { std::lock_guard<std::mutex> device(sender.lock); usb.close(); reconnect.reset(); }
        else return invalid();
        if(visual().isEmpty()) { audio.kill(); samples.clear(); }
        else startAudio();
        save(); lastFrame=0;
        return {{"ok",true},{"message",uiText("Cambio aplicado")}};
    }
    // How often the main loop must wake: the animation frame time while one runs
    // (so 15 and 30 FPS are real), otherwise the usual 125 ms.
    int tickInterval() const {
        bool game=settings["game"].toBool()&&metrics.cpu>75;
        bool animated=(!game&&!visual().isEmpty())||animatedLayouts.contains(settings["layout"].toString());
        return animated?std::min(125,1000/frameRate()):125;
    }
    // The chosen rate, or Auto (see AutoRate): 2–30 by measured motion.
    int frameRate() const {
        int chosen=settings["fps"].toInt();
        return chosen>0?chosen:autoRate.fps;
    }
    // Turns a picture (≤ 20 MB) into text art in picture.txt. Qt decodes the
    // file (PNG/JPEG/WebP, or SVG when Qt can) under size limits and the
    // module converts it to braille itself: no other program ever sees the
    // file. Only the art is kept, never a copy of the picture. Returns an
    // error or "".
    QString pictureFrom(const QString &path) {
        QFileInfo input(path);
        if(!input.isFile()) return uiText("No se encontró el archivo seleccionado.");
        if(input.size()>20*1024*1024) return uiText("El archivo supera 20 MB.");
        QImageReader reader(input.canonicalFilePath());
        reader.setAllocationLimit(256);
        // Qt picks the decoder from the content; only these are accepted.
        if(!QList<QByteArray>{"png","jpeg","webp","svg"}.contains(reader.format())) return uiText("Selecciona una imagen PNG/JPG/WebP/SVG.");
        QSize size=reader.size();
        if(!size.isValid()||size.width()>10000||size.height()>10000) return uiText("No se pudo leer la imagen.");
        reader.setScaledSize(size.scaled(1200,1200,Qt::KeepAspectRatio));
        QImage image=reader.read();
        if(image.isNull()) return uiText("No se pudo leer la imagen.");
        // Braille art (2×4 dots per character) made by the module itself; the
        // block conversion remains for fonts or pictures where it reads better.
        QStringList art=scenes::imageToBraille(image);
        if(art.isEmpty()) art=scenes::imageToBlocks(image);
        if(art.isEmpty()) return uiText("No se pudo leer la imagen.");
        QSaveFile file(stateDir+"/picture.txt");
        if(!file.open(QIODevice::WriteOnly)) return uiText("No se pudo guardar la imagen.");
        file.write(art.join('\n').toUtf8());
        if(!file.commit()) return uiText("No se pudo guardar la imagen.");
        picture.setSource(stateDir+"/picture.txt");
        return {};
    }
    void tick() {
        qint64 now=QDateTime::currentMSecsSinceEpoch();
        if(now-lastSample>=1000) {
            metrics.sample(); lastSample=now;
        }
        pollUsb(now);
        if(!visual().isEmpty()&&now-lastAudioRetry>=5000) { lastAudioRetry=now; startAudio(); }
        bool game=settings["game"].toBool()&&metrics.cpu>75;
        QString active=game?QString():visual(), layout=settings["layout"].toString();
        bool animated=!active.isEmpty()||animatedLayouts.contains(layout);
        // Static layouts change once a second at most; animations use the chosen rate.
        int frameMs=animated?1000/frameRate():1000;
        // The timer can fire a few ms early; a strict check would skip every other frame.
        if(now-lastFrame<frameMs-frameMs/8) return;
        if(!active.isEmpty()) analyze();
        phase+=frameMs/1000.0;
        if(active.isEmpty()&&layout=="matrix") { rain.step(frameMs/1000.0); rainPortrait.step(frameMs/1000.0); }
        // swayshell, Métricas FX and Picture FX: run an effect, hold, next one.
        if(active.isEmpty()&&layout=="swayshell") logo.step(frameMs/1000.0);
        if(active.isEmpty()&&layout=="fx") fx.step(frameMs/1000.0);
        if(active.isEmpty()&&layout=="picture") picture.step(frameMs/1000.0);
        QElapsedTimer cost; cost.start();
        QImage image=render(settings["layout"].toString(),active);
        drawMs=drawMs*.9+cost.nsecsElapsed()/1e6*.1; cost.restart();
        if(animated&&settings["fps"].toInt()==0) { autoRate.update(AutoRate::motion(image,previousFrame),metrics.cpu,now); previousFrame=image; }
        if(!offline) sender.submit(image,settings["orientation"].toInt());
        lastFrame=now;
        framesSent=sender.sent; sendMs=sender.sendMs;
        if(now-fpsSince>=1000) { fpsNow=(framesSent-fpsFrames)*1000.0/std::max<qint64>(1,now-fpsSince); fpsFrames=framesSent; fpsSince=now; }
    }
    // True when listen() found another engine answering on the socket and left it alone.
    bool socketInUse = false;
    bool listen() {
        // Never steal the socket of a live engine: only a dead one's leftover is removed.
        {
            QLocalSocket probe; probe.connectToServer(socketPath);
            if(probe.waitForConnected(200)) { socketInUse = true; probe.abort(); return false; }
        }
        QLocalServer::removeServer(socketPath);
        server.setSocketOptions(QLocalServer::UserAccessOption);
        if(!server.listen(socketPath)) return false;
        QObject::connect(&server,&QLocalServer::newConnection,[&] {
            while(server.hasPendingConnections()) {
                QLocalSocket *client=server.nextPendingConnection();
                auto received=std::make_shared<QByteArray>();
                QObject::connect(client,&QLocalSocket::readyRead,client,[&,client,received] {
                    *received+=client->readAll();
                    if(received->size()>8192) { client->disconnectFromServer(); return; }
                    if(!received->contains('\n')) return;
                    QJsonParseError error; auto request=QJsonDocument::fromJson(received->split('\n').first(),&error);
                    QJsonObject response=error.error==QJsonParseError::NoError&&request.isObject()?command(request.object()):QJsonObject{{"ok",false},{"message",uiText("JSON no válido")}};
                    client->write(QJsonDocument(response).toJson(QJsonDocument::Compact)+'\n');
                    client->disconnectFromServer();
                });
                QObject::connect(client,&QLocalSocket::disconnected,client,&QObject::deleteLater);
                QTimer::singleShot(3000,client,[client] { if(client->state()!=QLocalSocket::UnconnectedState) client->disconnectFromServer(); });
            }
        });
        return true;
    }
};

int main(int argc,char **argv) {
    qputenv("QT_QPA_PLATFORM","offscreen");
    qunsetenv("QT_QPA_PLATFORMTHEME");
    QGuiApplication app(argc,argv);
    app.setApplicationName("thermalright-lcd");
    QStringList args=app.arguments();
    // --device VID:PID picks a model from the device table (default: the first one).
    const DeviceModel *selected=&deviceTable[0];
    if(int at=args.indexOf("--device"); at>=0) {
        selected=at+1<args.size()?findDevice(args[at+1]):nullptr;
        if(!selected) { QTextStream(stderr)<<uiText("Modelo no compatible; modelos disponibles:"); for(const DeviceModel &known:deviceTable) QTextStream(stderr)<<' '<<known.id; QTextStream(stderr)<<'\n'; return 2; }
    }
    if(args.contains("--self-test")) {
        // Before any Usb exists: the self-test never opens or writes a real USB device.
        Usb::realAccessForbidden=true;
        QTemporaryDir testState;
        qputenv("XDG_STATE_HOME", testState.path().toUtf8());
        // Every engine of the self-test reads its metrics from these empty folders,
        // never from the machine's real /sys or /proc (a hwmon sensor can be a USB device).
        const QString emptySys=testState.path()+"/empty-sys", emptyProc=testState.path()+"/empty-proc";
        QDir().mkpath(emptySys); QDir().mkpath(emptyProc);
        QByteArray jpeg=QByteArray::fromHex("ffd8ff00ffd9"); auto packet=framePacket(jpeg,selected->width,selected->height);
        // Says on stderr which check failed and what the engine really returned, so a
        // failing run explains itself (the build and the tests show that text).
        // There is no `ok` to chain: every check goes through expect(), which needs a
        // description and counts the failure; the result is whether the count is zero.
        // Each action (a command, a timer step, a sample...) sits in its own statement,
        // so a failed check can never skip the actions of the next ones.
        int failures=0;
        auto expect=[&failures](bool condition,const char *what,const QString &got=QString()) {
            if(condition) return;
            ++failures;
            QTextStream(stderr)<<"FAIL: "<<QString::fromUtf8(what)<<(got.isEmpty()?QString():QString::fromUtf8(" -> «")+got+QString::fromUtf8("»"))<<'\n';
        };
        expect(packet.size()==512,"a frame packet is one 512-byte report",QString::number(packet.size()));
        expect(packet.left(4)==QByteArray::fromHex("dadbdcdd"),"the packet starts with the DA DB DC DD magic",QString::fromLatin1(packet.left(4).toHex()));
        expect(packet.size()>=20,"the packet holds the whole 20-byte header",QString::number(packet.size()));
        if(packet.size()>=20) {
            expect(qFromLittleEndian<quint16>(packet.constData()+8)==selected->width,"the packet header carries the model width");
            expect(qFromLittleEndian<quint16>(packet.constData()+10)==selected->height,"the packet header carries the model height");
            expect(qFromLittleEndian<quint32>(packet.constData()+16)==quint32(jpeg.size()),"the packet header carries the JPEG size");
            expect(packet.mid(20,jpeg.size())==jpeg,"the JPEG bytes follow the 20-byte header");
        }
        // A second packet must span multiple full 512-byte reports.
        const int longPacket=framePacket(QByteArray(1000,'x'),selected->width,selected->height).size();
        expect(longPacket==1024,"a 1000-byte JPEG spans two full 512-byte reports",QString::number(longPacket));
        // The header takes the size from the model row, not from a constant: a
        // hypothetical 800×480 row writes 800×480 and leaves the layouts alone.
        {
            const auto other=framePacket(jpeg,800,480);
            expect(other.size()>=20,"a packet for another model row holds the whole header",QString::number(other.size()));
            if(other.size()>=20) {
                expect(qFromLittleEndian<quint16>(other.constData()+8)==800,"the header width comes from the model row (800)");
                expect(qFromLittleEndian<quint16>(other.constData()+10)==480,"the header height comes from the model row (480)");
            }
        }
        // A panel with another proportion gets the whole canvas, centered and
        // never stretched: one scale factor, bars for the rest.
        {
            const QSize canvas(W,H);
            expect(fitRect(canvas,canvas)==QRect(0,0,W,H),"a panel of the canvas size is filled completely");
            expect(fitRect(canvas,QSize(800,480))==QRect(0,90,800,300),"an 800×480 panel gets a centered 800×300 area");
            expect(fitRect(canvas,QSize(320,240))==QRect(0,60,320,120),"a 320×240 panel gets a centered 320×120 area");
            for(const QSize &panel:{QSize(800,480),QSize(320,240),QSize(1920,480),QSize(480,320),QSize(H,W),QSize(1,1)}) {
                const QRect shown=fitRect(canvas,panel);
                const QString which=QString::number(panel.width())+QString::fromUtf8("×")+QString::number(panel.height());
                expect(QRect(QPoint(0,0),panel).contains(shown),"the fitted area stays inside the panel",which);
                expect(std::abs(shown.width()*H-shown.height()*W)<=std::max(W,H),"the fitted area keeps the canvas proportion (never stretched)",which);
            }
            QImage white(W,H,QImage::Format_RGB32); white.fill(Qt::white);
            const QImage wide=fitToPanel(white,QSize(800,480));
            expect(wide.size()==QSize(800,480),"a fitted picture has the size of the panel");
            expect(QColor(wide.pixel(400,240))==QColor(Qt::white),"the center of a fitted picture shows the canvas");
            expect(QColor(wide.pixel(400,40))==QColor(Qt::black),"the bar above a fitted picture is black");
            expect(QColor(wide.pixel(400,440))==QColor(Qt::black),"the bar below a fitted picture is black");
            const QImage same=fitToPanel(white,canvas);
            expect(same.size()==canvas,"a panel of the canvas size is not resized");
            expect(QColor(same.pixel(3,3))==QColor(Qt::white),"a panel of the canvas size has no bars");
        }
        // What goes on the wire depends on how the panel is MOUNTED (SUB), not
        // on the user's turn: 4 turns × 2 SUB values. A panel mounted turned
        // (sub == turnedSub) always gets height×width, any other one
        // width×height, filled completely (no bars); the layout is drawn
        // 1280×480 for turn 0/180 and 480×1280 for 90/270, and its marked
        // (red) top-left corner must land where the wire angle puts it
        // (TL → TR → BR → BL for 0, 90, 180, 270° clockwise).
        {
            struct Turn { bool turned; int turn, angle; };
            const Turn cases[] = {
                {true, 0, 90}, {true, 90, 0}, {true, 180, 270}, {true, 270, 180},
                {false, 0, 0}, {false, 90, 270}, {false, 180, 180}, {false, 270, 90},
            };
            const int otherSub=(selected->turnedSub+1)&0xff;
            expect(otherSub!=selected->turnedSub,"the other SUB value differs from the turned one");
            for(const Turn &item:cases) {
                const int sub=item.turned?selected->turnedSub:otherSub;
                const QSize panel=item.turned?QSize(selected->height,selected->width):QSize(selected->width,selected->height);
                const QString which=QString("turn ")+QString::number(item.turn)+(item.turned?", mounted turned":", mounted straight");
                const WirePlan plan=wirePlan(*selected,sub,item.turn);
                expect(plan.angle==item.angle,"the wire angle follows the mount and the turn",which+": "+QString::number(plan.angle)+" (expected "+QString::number(item.angle)+")");
                expect(plan.panel==panel,"the wire panel follows the mount",which);
                QImage layout(item.turn%180?QSize(H,W):QSize(W,H),QImage::Format_RGB32);
                layout.fill(Qt::white);
                { QPainter mark(&layout); mark.fillRect(0,0,40,40,Qt::red); }
                const QImage wire=wireFrame(layout,*selected,sub,item.turn);
                expect(wire.size()==panel,"the wire frame fills the whole panel",which);
                if(wire.size()!=panel) continue;
                const QPoint corners[4]={{5,5},{panel.width()-6,5},{panel.width()-6,panel.height()-6},{5,panel.height()-6}};
                for(int corner=0;corner<4;++corner)
                    expect(QColor(wire.pixel(corners[corner]))==QColor(corner==item.angle/90?Qt::red:Qt::white),"the marked corner lands where the wire angle puts it",which+", corner "+QString::number(corner));
            }
            // Another row (800×480) follows the same rule with its own size.
            static constexpr DeviceModel wide={"0000:0800","Wide",0,0,800,480,{1,0,0,0},2};
            expect(wirePlan(wide,2,0).panel==QSize(480,800),"a turned 800×480 row gets height×width at turn 0");
            expect(wirePlan(wide,2,90).panel==QSize(480,800),"a turned 800×480 row gets height×width at turn 90");
            expect(wirePlan(wide,0,0).panel==QSize(800,480),"a straight 800×480 row gets width×height at turn 0");
            expect(wirePlan(wide,0,90).panel==QSize(800,480),"a straight 800×480 row gets width×height at turn 90");
        }
        // USB reconnection: at once, then every 5 s while unplugged; never when
        // connected or offline; the "reconnect" order makes the next tick retry.
        // due() is (offline, connected, now).
        {
            ReconnectTimer timer;
            const bool atOnce=timer.due(false,false,100000);
            expect(atOnce,"an unplugged timer is due at once");
            expect(timer.attempts==1,"the first due counts one attempt",QString::number(timer.attempts));
            const bool oneMillisecond=timer.due(false,false,100001);
            const bool justBefore=timer.due(false,false,104999);
            expect(!oneMillisecond,"the timer is not due 1 ms after an attempt");
            expect(!justBefore,"the timer is not due 4.999 s after an attempt");
            expect(timer.attempts==1,"waiting counts no attempt",QString::number(timer.attempts));
            const bool afterFive=timer.due(false,false,105000);
            expect(afterFive,"the timer is due again 5 s after an attempt");
            expect(timer.attempts==2,"the second due counts two attempts",QString::number(timer.attempts));
            const bool whenConnected=timer.due(false,true,200000);
            const bool whenOffline=timer.due(true,false,200000);
            expect(!whenConnected,"a connected timer is never due");
            expect(!whenOffline,"an offline timer is never due");
            expect(timer.attempts==2,"a connected or offline timer counts no attempt",QString::number(timer.attempts));
            const bool afterWaiting=timer.due(false,false,205000);
            expect(afterWaiting,"the timer is due again once unplugged for 5 s");
            expect(timer.attempts==3,"the third due counts three attempts",QString::number(timer.attempts));
            timer.reset();
            const bool afterReset=timer.due(false,false,205001);
            expect(afterReset,"after reset() the next check is due at once");
            expect(timer.attempts==4,"the due after reset() counts a fourth attempt",QString::number(timer.attempts));
        }
        // Every Usb of the self-test gets a FAKE open, injected here: whatever the
        // self-test asks for, nothing can reach a real USB device (and, as a second
        // barrier, Usb::realAccessForbidden refuses and counts any real open).
        auto isolate=[](Engine &target) { target.usb.fakeOpen=[] { return false; }; };
        Engine engine(*selected,true,emptySys,emptyProc); isolate(engine);
        expect(engine.metrics.sysRoot==emptySys&&engine.metrics.procRoot==emptyProc,"the self-test engines read their metrics from empty folders, not from the real /sys and /proc",engine.metrics.sysRoot+" "+engine.metrics.procRoot);
        // Whether the engine accepted a command (the "ok" of its answer).
        auto accepted=[&engine](const QString &name,const QJsonArray &arguments) { return engine.command({{"command",name},{"args",arguments}})["ok"].toBool(); };
        engine.reconnect.last=123456789;
        const bool offlineReconnectAnswered=engine.command({{"command","reconnect"},{"args",QJsonArray{}}})["ok"].toBool();
        expect(offlineReconnectAnswered,"the reconnect order is accepted by an offline engine");
        expect(engine.reconnect.last==0,"the reconnect order makes the next tick retry at once",QString::number(engine.reconnect.last));
        expect(!engine.usbConnected(),"an engine that never opened the USB link is not connected");
        const bool offlineDue=engine.reconnect.due(true,false,Q_INT64_C(9000000000000));
        expect(!offlineDue,"an offline timer is never due");
        expect(engine.reconnect.attempts==0,"an offline timer counts no attempt",QString::number(engine.reconnect.attempts));
        // A reconnection poll (pollUsb) that is due opens the USB link; one that is
        // not due, connected or offline never does. Counted with an injected counter
        // and with Usb::openCalls on engines whose open is the fake one above (the
        // "ffff:ffff" model is only a name: the fake open never looks at the bus).
        // tick(), what the timer really calls, is run at the end of the block.
        {
            ReconnectTimer timer; int opened=0; auto open=[&opened] { ++opened; };
            const bool firstStep=reconnectStep(timer,false,false,100000,open);
            expect(firstStep&&opened==1,"a due step opens once",QString::number(opened));
            const bool earlyStep=reconnectStep(timer,false,false,104999,open);
            expect(!earlyStep&&opened==1,"a step before 5 s does not open",QString::number(opened));
            const bool lateStep=reconnectStep(timer,false,false,105000,open);
            expect(lateStep&&opened==2,"a step after 5 s opens again",QString::number(opened));
            const bool connectedStep=reconnectStep(timer,false,true,300000,open);
            const bool offlineStep=reconnectStep(timer,true,false,300000,open);
            expect(!connectedStep&&!offlineStep&&opened==2,"a connected or offline step never opens",QString::number(opened));
            static constexpr DeviceModel unplugged={"ffff:ffff","Unplugged",0xffff,0xffff,1280,480,{1,0,0,0},2};
            Engine live(unplugged,false,emptySys,emptyProc); isolate(live);
            expect(live.usb.openCalls==0,"a new engine has not opened the USB link",QString::number(live.usb.openCalls));
            const bool poll1=live.pollUsb(100000); const int calls1=live.usb.openCalls; const bool connected1=live.usbConnected();
            expect(poll1&&calls1==1,"the first poll opens the USB link",QString::number(calls1));
            expect(!connected1,"the fake open leaves the engine not connected");
            const bool poll2=live.pollUsb(100001); const int calls2=live.usb.openCalls;
            expect(!poll2&&calls2==1,"a poll before 5 s does not open",QString::number(calls2));
            const bool poll3=live.pollUsb(105000); const int calls3=live.usb.openCalls;
            expect(poll3&&calls3==2,"a poll after 5 s opens again",QString::number(calls3));
            const bool reconnectAnswered=live.command({{"command","reconnect"},{"args",QJsonArray{}}})["ok"].toBool();
            const bool poll4=live.pollUsb(105001); const int calls4=live.usb.openCalls;
            expect(reconnectAnswered,"the reconnect order is accepted");
            expect(poll4&&calls4==3,"after a reconnect order the next poll opens at once",QString::number(calls4));
            const bool offlinePoll=engine.pollUsb(Q_INT64_C(9000000000000));
            expect(!offlinePoll&&engine.usb.openCalls==0,"an offline poll never opens",QString::number(engine.usb.openCalls));
            // tick() itself, the call the timer makes (it also samples the metrics,
            // renders and hands the frame to the sender, which drops it: the link is
            // never connected). Not due: no opening; a "reconnect" order makes it due.
            live.reconnect.last=Q_INT64_C(9000000000000);
            live.tick();
            const int callsNotDue=live.usb.openCalls;
            const bool reconnectAnswered2=live.command({{"command","reconnect"},{"args",QJsonArray{}}})["ok"].toBool();
            live.tick();
            const int callsDue=live.usb.openCalls;
            expect(callsNotDue==3,"a tick that is not due does not open the USB link",QString::number(callsNotDue));
            expect(reconnectAnswered2,"the reconnect order is accepted before a tick");
            expect(callsDue==4,"a due tick opens the USB link once",QString::number(callsDue));
            Engine quiet(unplugged,true,emptySys,emptyProc); isolate(quiet);
            quiet.reconnect.last=0;
            quiet.tick();
            expect(quiet.usb.openCalls==0,"a tick of an offline engine never opens the USB link",QString::number(quiet.usb.openCalls));
            // libusb itself (which walks the bus and starts its hotplug watcher) is only
            // started by a real open(): never by building, ticking or being offline.
            expect(!engine.usb.libusbStarted()&&!live.usb.libusbStarted()&&!quiet.usb.libusbStarted(),"no engine of the self-test starts libusb, and an offline engine never does");
        }
        for(const QString &layout:layouts) {
            const QImage image=engine.render(layout,"");
            expect(!image.isNull(),"every layout renders",layout);
            expect(image.size()==QSize(W,H),"every layout renders at the canvas size",layout);
        }
        for(const QString &id:visualIds) {
            const QImage image=engine.render("focus",id);
            expect(!image.isNull(),"every audio visualizer renders",id);
        }
        const bool brightnessTooHigh=accepted("brightness",QJsonArray{"101"});
        expect(!brightnessTooHigh,"a brightness above 100 is refused");
        const bool themeEscapes=accepted("theme",QJsonArray{"../../unknown"});
        expect(!themeEscapes,"a theme name that climbs out of the library is refused");
        // The panel pushes the swayshell colors: validated, applied and persisted;
        // anything that is not a #RRGGBB color is refused and changes nothing.
        {
            auto colors=[](const QString &accent,const QString &background) {
                return QJsonObject{{"name","midnight"},{"font","monospace"},{"background",background},{"foreground","#dddddd"},{"accent",accent},{"muted","#777777"},{"green","#00ff00"}};
            };
            auto send=[&](const QJsonObject &data) { return engine.command({{"command","palette"},{"args",QJsonArray{QString::fromUtf8(QJsonDocument(data).toJson(QJsonDocument::Compact))}}}); };
            const bool firstApplied=send(colors("#123456","#eeeeee"))["ok"].toBool();
            expect(firstApplied,"valid #RRGGBB colors are accepted");
            expect(engine.palette.accent.name()=="#123456","the accent color is applied",engine.palette.accent.name());
            expect(engine.palette.background.name()=="#eeeeee","the background color is applied",engine.palette.background.name());
            const bool namedAccent=send(colors("red","#111111"))["ok"].toBool();
            expect(!namedAccent,"an accent that is not #RRGGBB is refused");
            expect(engine.palette.accent.name()=="#123456","a refused accent changes nothing",engine.palette.accent.name());
            const bool functionBackground=send(colors("#abcdef","url(x)"))["ok"].toBool();
            expect(!functionBackground,"a background that is not #RRGGBB is refused");
            expect(engine.palette.background.name()=="#eeeeee","a refused background changes nothing",engine.palette.background.name());
            const bool secondApplied=send(colors("#abcdef","#111111"))["ok"].toBool();
            expect(secondApplied,"a second valid palette is accepted");
            expect(engine.palette.name=="midnight","the palette keeps its name",engine.palette.name);
            Palette stored; stored.load(engine.stateDir+"/palette.json");
            expect(stored.accent.name()=="#abcdef","the accent color is persisted",stored.accent.name());
            expect(stored.background.name()=="#111111","the background color is persisted",stored.background.name());
            const bool notJson=accepted("palette",QJsonArray{"{not json"});
            expect(!notJson,"a palette that is not JSON is refused");
        }
        const bool statusRings=accepted("status",QJsonArray{"rings"});
        expect(statusRings,"status accepts a known preview name");
        expect(QFileInfo::exists(engine.stateDir+"/previews/rings.png"),"status writes the preview file");
        const bool statusEscapes=accepted("status",QJsonArray{"../rings"});
        expect(!statusEscapes,"status refuses a name that climbs out of the previews folder");
        // The sender thread takes frames while the main thread asks about USB.
        for(int i=0;i<50;++i) {
            engine.sender.submit(QImage(W,H,QImage::Format_RGB32),0);
            const bool connected=engine.usbConnected();
            expect(!connected,"an engine that never opened the USB link stays disconnected while the sender takes frames",QString::number(i));
        }
        // Animations move only when stepped; frame rates are a fixed menu.
        for(int i=0;i<40;++i) { engine.rain.step(.125); engine.rainPortrait.step(.125); engine.logo.step(.25); engine.fx.step(.25); }
        const QImage matrixImage=engine.render("matrix","");
        expect(!matrixImage.isNull(),"the matrix layout renders after its animation ran");
        const QImage brandingImage=engine.render("swayshell","");
        expect(!brandingImage.isNull(),"the swayshell layout renders after its animation ran");
        const QImage brandingPreview=engine.render("swayshell","",true);
        expect(!brandingPreview.isNull(),"the swayshell preview renders");
        const QImage fxImage=engine.render("fx","");
        expect(!fxImage.isNull(),"the fx layout renders");
        expect(engine.fx.lines.size()==3,"the fx layout has three rows",QString::number(engine.fx.lines.size()));
        expect(!engine.fx.lines.isEmpty()&&engine.fx.lines[0].startsWith("CPU"),"the first fx row is the CPU");
        // Every effect draws, whatever the time inside the cycle.
        for(int i=0;i<scenes::LogoScene::EffectCount*3;++i) {
            engine.logo.step(scenes::LogoScene::revealSeconds+scenes::LogoScene::holdSeconds);
            const QImage image=engine.render("swayshell","");
            expect(!image.isNull(),"every logo effect renders",QString::number(i));
        }
        // Picture FX: a picture becomes braille art within 160×40; bad input is refused.
        {
            QImage photo(400,200,QImage::Format_RGB32); photo.fill(Qt::black);
            QPainter pp(&photo); pp.setBrush(Qt::white); pp.drawEllipse(QPointF(200,100),80,80); pp.end();
            QString png=testState.path()+"/photo.png";
            const bool photoSaved=photo.save(png);
            expect(photoSaved,"the test photo can be written",png);
            const bool pictureAccepted=accepted("picture",QJsonArray{png});
            expect(pictureAccepted,"a real picture is accepted");
            expect(engine.settings["layout"]=="picture","a picture switches the layout to picture");
            QFile storedFile(engine.stateDir+"/picture.txt");
            const bool storedOpened=storedFile.open(QIODevice::ReadOnly);
            expect(storedOpened,"the picture art is stored in the state directory",storedFile.fileName());
            QStringList stored=QString::fromUtf8(storedFile.readAll()).split('\n');
            auto braille=[](const QString &line) { for(QChar ch:line) if(ch.unicode()>0x2800&&ch.unicode()<=0x28FF) return true; return false; };
            expect(stored.size()==40,"the stored art has 40 rows",QString::number(stored.size()));
            if(stored.size()==40) {
                expect(stored[20].size()==160,"the stored art rows are 160 characters wide",QString::number(stored[20].size()));
                expect(braille(stored[20]),"the middle row of the stored art draws the subject");
                expect(!braille(stored[0]),"the top row of the stored art is empty");
            }
            expect(engine.picture.lines.size()>0,"the loaded art has rows");
            expect(engine.picture.lines.size()<=40,"the loaded art has at most 40 rows",QString::number(engine.picture.lines.size()));
            expect(braille(engine.picture.lines.join("")),"the loaded art draws the subject");
            // A light picture with a dark subject is inverted: the subject is drawn, not the background.
            {
                QImage light(400,200,QImage::Format_RGB32); light.fill(Qt::white);
                QPainter lp(&light); lp.setBrush(Qt::black); lp.drawEllipse(QPointF(200,100),80,80); lp.end();
                const QStringList art=scenes::imageToBraille(light);
                expect(art.size()==40,"a light picture becomes 40 rows of art",QString::number(art.size()));
                if(art.size()==40) {
                    expect(braille(art[20]),"the dark subject of a light picture is drawn");
                    expect(!braille(art[0]),"the light background of a light picture is not drawn");
                }
            }
            // The block conversion draws full blocks.
            expect(scenes::imageToBlocks(photo).join("").contains(QChar(0x2588)),"the block conversion draws full blocks");
            expect(QFileInfo::exists(engine.stateDir+"/picture.txt"),"the stored art is still there");
            const QImage pictureImage=engine.render("picture","");
            expect(!pictureImage.isNull(),"the picture layout renders");
            QFile fake(testState.path()+"/fake.png");
            const bool fakeOpened=fake.open(QIODevice::WriteOnly);
            expect(fakeOpened,"the fake picture can be written",fake.fileName());
            fake.write("not an image"); fake.close();
            const bool fakeAccepted=accepted("picture",QJsonArray{fake.fileName()});
            expect(!fakeAccepted,"a file that is not an image is refused");
            const bool missingAccepted=accepted("picture",QJsonArray{testState.path()+"/missing.png"});
            expect(!missingAccepted,"a missing picture is refused");
            QFile plain(testState.path()+"/plain.txt");
            const bool plainOpened=plain.open(QIODevice::WriteOnly);
            expect(plainOpened,"the plain text file can be written",plain.fileName());
            plain.write("just some text, no picture\n"); plain.close();
            const bool textAccepted=accepted("picture",QJsonArray{plain.fileName()});
            expect(!textAccepted,"an existing text file that is not a picture is refused");
            // Content decides: a script named .png is never taken for an image and keeps the art.
            const QStringList before=engine.picture.lines;
            QFile disguised(testState.path()+"/trick.png");
            const bool disguisedOpened=disguised.open(QIODevice::WriteOnly);
            expect(disguisedOpened,"the disguised script can be written",disguised.fileName());
            disguised.write("push graphic-context\nviewbox 0 0 640 480\nimage over 0,0 0,0 'file:///etc/hostname'\npop graphic-context\n"); disguised.close();
            const bool disguisedAccepted=accepted("picture",QJsonArray{disguised.fileName()});
            expect(!disguisedAccepted,"a script named .png is never taken for an image");
            expect(engine.picture.lines==before,"a refused picture keeps the art already loaded");
            engine.settings["layout"]="focus";
        }
        const bool fps15=accepted("fps",QJsonArray{"15"});
        expect(fps15,"15 fps is accepted");
        expect(engine.settings["fps"].toInt()==15,"15 fps is stored",QString::number(engine.settings["fps"].toInt()));
        engine.settings["layout"]="matrix";
        expect(engine.tickInterval()==66,"the matrix layout ticks every 66 ms",QString::number(engine.tickInterval()));
        engine.settings["layout"]="focus";
        expect(engine.tickInterval()==125,"the focus layout ticks every 125 ms",QString::number(engine.tickInterval()));
        // Auto: rises at once with motion, falls a step a second, CPU caps at once.
        const bool fpsAuto=accepted("fps",QJsonArray{"auto"});
        expect(fpsAuto,"auto fps is accepted");
        expect(engine.settings["fps"].toInt(-1)==0,"auto fps is stored as 0",QString::number(engine.settings["fps"].toInt(-1)));
        {
            QImage still(W,H,QImage::Format_RGB32); still.fill(Qt::black);
            QImage moved=still; QPainter mp(&moved); mp.fillRect(0,0,W,H/4,Qt::white); mp.end();
            expect(AutoRate::motion(still,still)==0,"identical frames have no motion");
            expect(AutoRate::motion(still,moved)>.2,"a changed quarter of the frame is motion");
            expect(AutoRate::motion(still,QImage())==1,"a missing previous frame counts as full motion");
            AutoRate rate;
            rate.update(.2,10,0);
            expect(rate.fps==30,"motion raises the rate to 30 fps at once",QString::number(rate.fps));
            expect(rate.reason=="movimiento alto","the reason for a high rate is high motion",rate.reason);
            rate.update(0,10,500);
            expect(rate.fps==30,"the rate holds for the first second",QString::number(rate.fps));
            rate.update(0,10,1000);
            expect(rate.fps==20,"the rate falls one step after a second",QString::number(rate.fps));
            rate.update(0,10,2000); rate.update(0,10,3000); rate.update(0,10,4000);
            expect(rate.fps==2,"a still picture falls to 2 fps",QString::number(rate.fps));
            expect(rate.reason=="imagen quieta","the reason for a low rate is a still picture",rate.reason);
            rate.update(.2,90,4100);
            expect(rate.fps==4,"a busy CPU caps the rate at 4 fps at once",QString::number(rate.fps));
            expect(rate.reason=="CPU ocupada","the reason for the cap is the busy CPU",rate.reason);
            engine.autoRate=rate;
            expect(engine.frameRate()==4,"the engine follows the automatic rate",QString::number(engine.frameRate()));
        }
        const bool fpsOutsideMenu=accepted("fps",QJsonArray{"7"});
        expect(!fpsOutsideMenu,"a rate outside the menu is refused");
        const bool fpsNotNumber=accepted("fps",QJsonArray{"x"});
        expect(!fpsNotNumber,"a rate that is not a number is refused");
        // Clock format: 24 h by default, 12 h on request, anything else refused.
        expect(engine.clockText().size()==5,"the clock shows HH:MM by default",engine.clockText());
        expect(!engine.twelveHour(),"the clock is 24 h by default");
        const bool twelveAccepted=accepted("clock",QJsonArray{"12h"});
        expect(twelveAccepted,"12h is accepted");
        expect(engine.twelveHour(),"the 12 h format is applied");
        const QString twelveText=engine.clockText();
        expect(twelveText.endsWith(" AM")||twelveText.endsWith(" PM"),"the 12 h clock ends in AM or PM",twelveText);
        expect(!engine.clockText(false).contains("M"),"the clock without its suffix never shows AM or PM",engine.clockText(false));
        const bool thirteenAccepted=accepted("clock",QJsonArray{"13h"});
        expect(!thirteenAccepted,"an unknown clock format is refused");
        for(const QString &layout:layouts) {
            const QImage image=engine.render(layout,"");
            expect(!image.isNull(),"every layout renders with the 12 h clock",layout);
        }
        const bool twentyFourAccepted=accepted("clock",QJsonArray{"24h"});
        expect(twentyFourAccepted,"24h is accepted");
        // The branding art is plain text: control characters dropped, size capped,
        // and a missing file keeps the art already loaded.
        {
            QFile art(testState.path()+"/art.txt");
            const bool artOpened=art.open(QIODevice::WriteOnly);
            expect(artOpened,"the art file can be written",art.fileName());
            art.write("\x1b[31mAB\tC\nline2\n"+QByteArray(40000,'x')); art.close();
            scenes::LogoScene scene; scene.load(art.fileName());
            expect(scene.lines.size()==3,"the art keeps three lines (the rest is capped)",QString::number(scene.lines.size()));
            if(scene.lines.size()==3) {
                expect(scene.lines[0]=="[31mABC","control characters are dropped from the art",scene.lines[0]);
                expect(scene.lines[2].size()==160,"a long art line is capped at 160 characters",QString::number(scene.lines[2].size()));
            }
            QFile indented(testState.path()+"/indented.txt");
            const bool indentedOpened=indented.open(QIODevice::WriteOnly);
            expect(indentedOpened,"the indented art file can be written",indented.fileName());
            indented.write("\n    AB\n      C\n\n"); indented.close();
            scenes::LogoScene shifted; shifted.load(indented.fileName());
            expect(shifted.lines==QStringList({"AB","  C"}),"blank lines and the common indentation are removed from the art",shifted.lines.join("|"));
            scene.load(testState.path()+"/missing.txt");
            expect(scene.lines.size()==3,"a missing art file keeps the art already loaded",QString::number(scene.lines.size()));
        }
        // Fixed rows: CPU, GPU and RAM in every layout and orientation.
        expect(engine.fieldData().size()==3,"the fixed rows are CPU, GPU and RAM",QString::number(engine.fieldData().size()));
        const bool fieldsAccepted=accepted("fields",QJsonArray{"cpu"});
        expect(!fieldsAccepted,"the rows are fixed: the fields command is refused");
        for(const QString &layout:layouts) {
            engine.settings["orientation"]=90;
            const QImage image=engine.render(layout,"");
            expect(image.size()==QSize(H,W),"every layout renders turned 90° at height×width",layout);
        }
        engine.settings["orientation"]=0;
        for(const QString &layout:layouts) {
            const QImage image=engine.render(layout,"");
            expect(!image.isNull(),"every layout renders upright",layout);
            expect(image.size()==QSize(W,H),"every layout renders upright at the canvas size",layout);
        }
        for(int angle: {90,180,270,0}) {
            engine.settings["orientation"]=angle;
            const QImage image=engine.render("focus","");
            expect(image.size()==((angle==90||angle==270)?QSize(H,W):QSize(W,H)),"the focus layout follows the orientation",QString::number(angle));
        }
        qputenv("LC_ALL","en_US.UTF-8");
        const QString environmentEnglish=uiText("No se pudo iniciar libusb");
        expect(environmentEnglish=="Could not initialize libusb","the environment language picks English",environmentEnglish);
        qputenv("LC_ALL","es_MX.UTF-8");
        const QString environmentSpanish=uiText("No se pudo iniciar libusb");
        expect(environmentSpanish=="No se pudo iniciar libusb","the environment language picks Spanish",environmentSpanish);
        // The panel language travels in each request and wins over the environment;
        // stored errors are translated when read, in the language of the moment.
        {
            Usb stored(*selected);
            stored.fail("Panel PM=%1 SUB=%2 no compatible con %3",{"1","2","X"});
            // command() changes the language of the process: run it first and keep its
            // answer, then read the texts. Never both in one expression: C++ leaves the
            // order of the operands unspecified (uiText could run before the change).
            const QString spanishSource=QString::fromUtf8("Acción o valor no válido");
            const QString answerEnglish=engine.command({{"command","brightness"},{"args",QJsonArray{"101"}},{"lang","en"}})["message"].toString();
            const bool spanishAfterEnglish=uiSpanish();
            const QString expectedEnglish=uiText("Acción o valor no válido");
            expect(!spanishAfterEnglish,"lang=en must switch the engine to English",spanishAfterEnglish?"Spanish":"English");
            expect(expectedEnglish!=spanishSource,"the English catalog must translate the message",expectedEnglish);
            expect(answerEnglish==expectedEnglish,"command answer for lang=en",answerEnglish+" (expected "+expectedEnglish+")");
            const QString storedEnglish=stored.errorText();
            expect(storedEnglish=="Panel PM=1 SUB=2 is not supported by X","stored error read in English",storedEnglish);
            const QString answerSpanish=engine.command({{"command","brightness"},{"args",QJsonArray{"101"}},{"lang","es"}})["message"].toString();
            const bool spanishAfterSpanish=uiSpanish();
            expect(answerSpanish==spanishSource,"command answer for lang=es",answerSpanish);
            expect(spanishAfterSpanish,"lang=es must switch the engine to Spanish",spanishAfterSpanish?"Spanish":"English");
            const QString storedSpanish=stored.errorText();
            expect(storedSpanish=="Panel PM=1 SUB=2 no compatible con X","stored error read in Spanish",storedSpanish);
            const bool unknownLanguageAccepted=engine.command({{"command","brightness"},{"args",QJsonArray{"50"}},{"lang","fr"}})["ok"].toBool();
            expect(unknownLanguageAccepted,"a valid order with an unknown language is still accepted");
            const bool spanishAfterUnknown=uiSpanish();
            expect(spanishAfterUnknown,"an unknown language keeps the previous one",spanishAfterUnknown?"Spanish":"English");
            stored.clearError();
            const QString clearedError=stored.errorText();
            expect(clearedError.isEmpty(),"cleared stored error is empty",clearedError);
            uiLanguageOverride().clear();
        }
        // A second engine must not steal the socket of a running one (no USB, no audio).
        {
            QTemporaryDir runtime; QByteArray previous=qgetenv("XDG_RUNTIME_DIR");
            qputenv("XDG_RUNTIME_DIR",runtime.path().toUtf8());
            Engine first(*selected,true,emptySys,emptyProc), second(*selected,true,emptySys,emptyProc);
            isolate(first); isolate(second);
            const bool firstListens=first.listen(); const bool firstShared=first.socketInUse;
            expect(firstListens&&!firstShared,"the first engine takes the socket");
            const bool secondListens=second.listen();
            expect(!secondListens&&second.socketInUse&&QFileInfo::exists(first.socketPath),"a second engine does not steal the socket");
            if(previous.isEmpty()) qunsetenv("XDG_RUNTIME_DIR"); else qputenv("XDG_RUNTIME_DIR",previous);
        }
        // Power sources against a fake sysfs tree.
        QTemporaryDir fakeSys;
        auto put=[&](const QString &file,const QByteArray &value) {
            QString path=fakeSys.path()+"/"+file; QDir().mkpath(QFileInfo(path).path());
            QFile out(path);
            const bool written=out.open(QIODevice::WriteOnly|QIODevice::Truncate);
            expect(written,"a fake sysfs file can be written",path);
            out.write(value);
        };
        auto drop=[&](const QString &file) { QFile::remove(fakeSys.path()+"/"+file); };
        Metrics m; m.sysRoot=fakeSys.path(); m.procRoot=fakeSys.path();
        m.sample();
        expect(m.power<0,"an empty sysfs tree has no power reading");
        expect(m.powerText()==QString::fromUtf8("—"),"an empty sysfs tree shows a dash",m.powerText());
        put("class/hwmon/hwmon0/name","coretemp"); put("class/hwmon/hwmon0/temp1_input","50000");
        put("class/hwmon/hwmon1/name","amdgpu"); put("class/hwmon/hwmon1/power1_average","45000000");
        put("class/hwmon/hwmon1/temp1_input","60000"); put("class/hwmon/hwmon1/device/gpu_busy_percent","80");
        put("class/hwmon/hwmon2/name","amdgpu"); put("class/hwmon/hwmon2/power1_input","5000000");
        put("class/hwmon/hwmon2/temp1_input","40000"); put("class/hwmon/hwmon2/device/gpu_busy_percent","3");
        put("class/hwmon/hwmon1/device/mem_info_vram_total","17179869184"); put("class/hwmon/hwmon1/device/mem_info_vram_used","1073741824");
        put("devices/system/cpu/cpu0/cpufreq/scaling_cur_freq","3000000"); put("devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq","4400000");
        put("devices/system/cpu/cpu1/cpufreq/scaling_cur_freq","1000000"); put("devices/system/cpu/cpu1/cpufreq/cpuinfo_max_freq","3300000");
        m.sample(1000);
        // Clock: average of the cores against the fastest top; VRAM of the busiest GPU.
        expect(qFuzzyCompare(m.cpuGHz,2.0),"the CPU clock is the average of the cores",QString::number(m.cpuGHz));
        expect(qFuzzyCompare(m.cpuMaxGHz,4.4),"the CPU top clock is the fastest core's",QString::number(m.cpuMaxGHz));
        expect(qFuzzyCompare(m.vramUsedGiB,1.0),"the VRAM used is the busiest GPU's",QString::number(m.vramUsedGiB));
        expect(qFuzzyCompare(m.vramTotalGiB,16.0),"the VRAM total is the busiest GPU's",QString::number(m.vramTotalGiB));
        // Coretemp has no power: GPU-only total is a lower bound. Both GPUs add up;
        // temperature and load follow the busiest one.
        expect(m.cpuPower<0,"coretemp reports no CPU power",QString::number(m.cpuPower));
        expect(qFuzzyCompare(m.gpuPower,50.0),"both GPUs add up their power",QString::number(m.gpuPower));
        expect(m.gpuTemp==60,"the GPU temperature follows the busiest GPU",QString::number(m.gpuTemp));
        expect(m.gpu==80,"the GPU load follows the busiest GPU",QString::number(m.gpu));
        expect(m.powerPartial,"a total without the CPU is flagged as a lower bound");
        expect(m.powerText()==QString::fromUtf8("≥50"),"a lower bound is shown with ≥",m.powerText());
        put("class/powercap/intel-rapl:0/max_energy_range_uj","1000000000");
        put("class/powercap/intel-rapl:0/energy_uj","999000000");
        m.sample(2000);
        expect(m.cpuPower<0,"a first RAPL reading has no delta, so no CPU power",QString::number(m.cpuPower));
        // The counter wraps at max_energy_range_uj: 999 J -> 1 J is 2 J in 1 s.
        put("class/powercap/intel-rapl:0/energy_uj","1000000");
        m.sample(3000);
        expect(qFuzzyCompare(m.cpuPower,2.0),"the RAPL counter wraps at its maximum range",QString::number(m.cpuPower));
        expect(!m.powerPartial,"a total with the CPU is not a lower bound");
        expect(m.powerSource=="components","the total comes from the components",m.powerSource);
        expect(m.powerText()=="52","the total adds CPU and GPUs",m.powerText());
        drop("class/powercap/intel-rapl:0/energy_uj");
        // Without a readable counter (root-only on most systems) there is no CPU power, never a guess.
        put("class/powercap/intel-rapl:0/energy_uj","garbage");
        m.sample(3500);
        expect(m.cpuPower<0,"an unreadable RAPL counter gives no CPU power",QString::number(m.cpuPower));
        drop("class/powercap/intel-rapl:0/energy_uj");
        // Intel discrete GPUs: energy counter turned into watts (3 J in 1 s).
        put("class/hwmon/hwmon3/name","xe"); put("class/hwmon/hwmon3/energy1_input","1000000");
        m.sample(4000);
        put("class/hwmon/hwmon3/energy1_input","4000000");
        m.sample(5000);
        expect(qFuzzyCompare(m.gpuPower,53.0),"an Intel discrete GPU energy counter becomes watts",QString::number(m.gpuPower));
        drop("class/hwmon/hwmon3/energy1_input");
        // Desktop estimate: detected parts, the tab's choices and the PSU loss.
        QTemporaryDir desk;
        auto putDesk=[&](const QString &file,const QByteArray &value) {
            QString path=desk.path()+"/"+file; QDir().mkpath(QFileInfo(path).path());
            QFile out(path);
            const bool written=out.open(QIODevice::WriteOnly|QIODevice::Truncate);
            expect(written,"a fake desktop sysfs file can be written",path);
            out.write(value);
        };
        putDesk("class/hwmon/hwmon0/name","spd5118"); putDesk("class/hwmon/hwmon1/name","spd5118");
        putDesk("class/hwmon/hwmon2/name","amdgpu"); putDesk("class/hwmon/hwmon2/power1_input","100000000");
        putDesk("class/powercap/intel-rapl:0/max_energy_range_uj","1000000000000"); QDir().mkpath(desk.path()+"/class/nvme/nvme0");
        putDesk("block/sda/removable","0"); putDesk("block/sda/queue/rotational","1");
        Metrics d; d.sysRoot=desk.path(); d.procRoot=desk.path();
        // The CPU counter grows 20 J a second: 20 W at every sample second.
        auto sampleDesk=[&](int second) { putDesk("class/powercap/intel-rapl:0/energy_uj",QByteArray::number(qint64(second)*20000000)); d.sample(qint64(second)*1000); };
        sampleDesk(1);
        // Off: RAM watts already show, the total stays CPU + GPU.
        sampleDesk(2);
        expect(d.estimateAvailable,"a desktop without a battery can estimate");
        expect(d.dimms==2,"two memory modules are detected",QString::number(d.dimms));
        expect(d.ddr=="DDR5","the memory generation is detected",d.ddr);
        expect(d.nvmes==1,"one NVMe drive is detected",QString::number(d.nvmes));
        expect(d.hdds==1,"one hard disk is detected",QString::number(d.hdds));
        expect(d.ssds==0,"no SATA SSD is detected",QString::number(d.ssds));
        expect(qFuzzyCompare(d.ramPower,8.0),"the RAM power shows even with the estimate off",QString::number(d.ramPower));
        expect(d.powerText()=="120","with the estimate off the total stays CPU + GPU",d.powerText());
        // On: 8 RAM + 4 NVMe + 6 HDD + 30 ATX + 3 plain fans 4.5 + 2 RGB fans 6 + pump 5 + 2 strips 8 = 71.5 W; Gold 90 %.
        d.estimate=QJsonObject{{"enabled",true},{"board","atx"},{"fans",3},{"rgbFans",2},{"cooler","pump"},{"rgbStrips",2},{"psu","gold"},{"dimms",2}};
        sampleDesk(3);
        expect(qFuzzyCompare(d.extraPower,71.5),"the estimate adds up the parts the tab chose",QString::number(d.extraPower));
        expect(d.estimateParts["drives"].toDouble()==10,"the estimate counts 10 W of drives",QString::number(d.estimateParts["drives"].toDouble()));
        expect(d.powerSource=="estimate","the total comes from the estimate",d.powerSource);
        expect(d.powerText()==QString::fromUtf8("≈213"),"the estimate adds the PSU loss and is shown with ≈",d.powerText());
        // A battery (laptop) turns the estimate off.
        QDir().mkpath(desk.path()+"/class/power_supply/BAT0");
        sampleDesk(4);
        expect(!d.estimateAvailable,"a battery turns the estimate off");
        expect(d.ramPower<0,"a battery hides the RAM power",QString::number(d.ramPower));
        expect(d.powerText()=="120","a battery leaves the total at CPU + GPU",d.powerText());
        const bool fansAccepted=accepted("estimate",QJsonArray{"fans","4"});
        expect(fansAccepted,"a valid fan count is accepted");
        expect(engine.settings["estimate"].toObject()["fans"].toInt()==4,"a valid fan count is stored",QString::number(engine.settings["estimate"].toObject()["fans"].toInt()));
        const bool psuAccepted=accepted("estimate",QJsonArray{"psu","gold"});
        expect(psuAccepted,"a known PSU rating is accepted");
        const bool fansTooMany=accepted("estimate",QJsonArray{"fans","99"});
        expect(!fansTooMany,"a fan count above the limit is refused");
        const bool psuUnknown=accepted("estimate",QJsonArray{"psu","diamond"});
        expect(!psuUnknown,"an unknown PSU rating is refused");
        const bool enabledNotBool=accepted("estimate",QJsonArray{"enabled","yes"});
        expect(!enabledNotBool,"an on/off value that is not true or false is refused");
        const bool unknownKey=accepted("estimate",QJsonArray{"x","1"});
        expect(!unknownKey,"an unknown estimate option is refused");
        const QJsonObject cleanedFans=cleanEstimate(QJsonObject{{"fans",-1},{"board","huge"},{"psu","gold"}});
        expect(cleanedFans["fans"].toInt()==3,"an out-of-range fan count falls back to 3",QString::number(cleanedFans["fans"].toInt()));
        const QJsonObject cleanedPsu=cleanEstimate(QJsonObject{{"psu","gold"}});
        expect(cleanedPsu["psu"]=="gold","a valid PSU rating is kept");
        m.sample(8000);
        expect(qFuzzyCompare(m.gpuPower,50.0),"the GPU power is back to 50 W without the Intel counter",QString::number(m.gpuPower));
        expect(qFuzzyCompare(m.power,50.0),"the total is the GPU power alone",QString::number(m.power));
        expect(m.powerPartial,"a total without the CPU is a lower bound again");
        put("class/power_supply/BAT0/status","Charging"); put("class/power_supply/BAT0/power_now","20000000");
        m.sample(9000);
        expect(m.powerSource=="components","a charging battery is not the power source",m.powerSource);
        put("class/power_supply/BAT0/status","Discharging");
        m.sample(10000);
        expect(m.powerSource=="battery","a discharging battery is the power source",m.powerSource);
        expect(m.powerText()=="20","the battery power is shown in watts",m.powerText());
        drop("class/power_supply/BAT0/power_now"); put("class/power_supply/BAT0/current_now","2000000"); put("class/power_supply/BAT0/voltage_now","12000000");
        m.sample(11000);
        expect(qFuzzyCompare(m.power,24.0),"the battery power is current × voltage when it has no power reading",QString::number(m.power));
        put("class/hwmon/hwmon4/name","corsairpsu"); put("class/hwmon/hwmon4/power1_input","180000000");
        m.sample(12000);
        expect(m.powerSource=="psu","a PSU that reports its power is the power source",m.powerSource);
        expect(m.powerText()=="180","the PSU power is shown in watts",m.powerText());
        expect(!m.powerPartial,"the PSU power is not a lower bound");
        // Nothing of the self-test may have reached a real USB device: every open
        // went to a fake one (blockedRealOpens counts the ones that would not have).
        expect(Usb::blockedRealOpens==0,"the self-test tried to open a real USB device",QString::number(Usb::blockedRealOpens));
        // Every failure printed its own line above; this one only says how many.
        if(failures>0) QTextStream(stderr)<<"FAIL: self-test: "<<failures<<" check(s) failed, each one listed above\n";
        const bool ok=failures==0;
        QTextStream(stdout)<<(ok?"PASS: packet alignment, geometry, native layouts, audio renderers, power sources and input validation\n":"FAIL\n");
        return ok?0:1;
    }
    // --offline touches no hardware, and --metrics and --probe read the real /sys and
    // open the device: the combination is refused before either of them runs.
    const bool offline=args.contains("--offline");
    if(offline&&(args.contains("--metrics")||args.contains("--probe"))) {
        QTextStream(stderr)<<uiText("No se puede combinar --offline con --probe ni --metrics")<<'\n';
        return 2;
    }
    if(args.contains("--metrics")) {
        // Two samples one second apart, so load and RAPL have a delta.
        Metrics m; m.sample(); QThread::sleep(1); m.sample();
        QTextStream(stdout)<<QJsonDocument(QJsonObject{{"cpu",m.cpu},{"gpu",m.gpu},{"cpuTemp",m.cpuTemp},{"gpuTemp",m.gpuTemp},{"cpuPower",m.cpuPower},{"gpuPower",m.gpuPower},{"power",m.power},{"powerText",m.powerText()},{"powerSource",m.powerSource},{"powerPartial",m.powerPartial}}).toJson(QJsonDocument::Compact)<<'\n';
        return 0;
    }
    if(args.contains("--probe")) {
        Usb usb(*selected); bool ok=usb.open();
        QTextStream(stdout)<<QJsonDocument(QJsonObject{{"ok",ok},{"pm",usb.pm},{"sub",usb.sub},{"error",usb.errorText()}}).toJson(QJsonDocument::Compact)<<'\n';
        return ok?0:1;
    }
    // --offline touches no hardware: no USB (reconnect never fires, libusb is never
    // started) and no real /sys or /proc either (a hwmon sensor may be a USB device),
    // so its metrics are read from empty folders that live as long as the engine.
    // Only --offline creates that temporary folder: a normal start creates none.
    // If that folder cannot be made the engine stops: it never falls back to a fixed path.
    std::unique_ptr<QTemporaryDir> offlineRoots;
    QString emptyRoot;
    if(offline) {
        offlineRoots=std::make_unique<QTemporaryDir>();
        if(!offlineRoots->isValid()||!QDir().mkpath(offlineRoots->path()+"/sys")||!QDir().mkpath(offlineRoots->path()+"/proc")) {
            QTextStream(stderr)<<uiText("No se pudo crear la carpeta temporal de --offline")<<'\n';
            return 1;
        }
        emptyRoot=offlineRoots->path();
    }
    Engine engine(*selected,offline,offline?emptyRoot+"/sys":QString("/sys"),offline?emptyRoot+"/proc":QString("/proc"));
    if(args.contains("--previews")) { engine.previews(); return 0; }
    QLockFile lock(engine.socketPath+".lock"); lock.setStaleLockTime(0);
    if(!lock.tryLock(100)) { QTextStream(stderr)<<uiText("El motor ya está ejecutándose")<<'\n'; return 1; }
    engine.previews();
    if(!engine.listen()) { QTextStream(stderr)<<(engine.socketInUse?uiText("El motor ya está ejecutándose"):engine.server.errorString())<<'\n'; return 1; }
    QTimer timer; timer.setTimerType(Qt::PreciseTimer);
    QObject::connect(&timer,&QTimer::timeout,[&]{ engine.tick(); if(timer.interval()!=engine.tickInterval()) timer.setInterval(engine.tickInterval()); });
    timer.start(125);
    return app.exec();
}
