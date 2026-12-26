// SPDX-License-Identifier: GPL-3.0-or-later
// Animated backgrounds for the Matrix and swayshell layouts. State only moves in
// step(), called by the frame loop; draw() never changes it, so previews and
// status renders do not advance the animation. Everything here is drawn by the
// module itself: no external program is started to produce the effects.
#pragma once
#include <QFile>
#include <QFont>
#include <QFontMetricsF>
#include <QImage>
#include <QPainter>
#include <QRandomGenerator>
#include <QStringList>
#include <QVector>
#include <algorithm>
#include <cmath>

namespace scenes {

// Plain ASCII so every monospace font has the glyphs (no tofu boxes).
static const QString glyphs = QStringLiteral("0123456789ABCDEFXZ$+-*/=<>:.|#%&@");

inline QChar glyph(quint32 seed) { return glyphs[int(seed % quint32(glyphs.size()))]; }
inline double ease(double x) { x = std::clamp(x, 0.0, 1.0); return 1 - std::pow(1 - x, 3); }
inline QColor mix(const QColor &a, const QColor &b, double t) {
    t = std::clamp(t, 0.0, 1.0);
    return QColor::fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                            a.blueF() + (b.blueF() - a.blueF()) * t, a.alphaF() + (b.alphaF() - a.alphaF()) * t);
}

// Block elements (U+2580–U+259F) drawn as rectangles, like terminals do, so
// art made of them is solid whatever the font. Braille patterns (U+2800–U+28FF)
// are drawn as their eight dots for the same reason. False for any other character.
inline bool drawBlock(QPainter &painter, const QRectF &cell, QChar ch, const QColor &color) {
    ushort code = ch.unicode();
    double x = cell.x(), y = cell.y(), w = cell.width() + 0.6, h = cell.height() + 0.6;
    if (code >= 0x2800 && code <= 0x28FF) {
        // Dot bits: 1 4 / 2 5 / 3 6 / 7 8 (column 0 then column 1, top to bottom).
        static const int column[8] = {0, 0, 0, 1, 1, 1, 0, 1}, row[8] = {0, 1, 2, 0, 1, 2, 3, 3};
        double radius = std::min(w / 2, h / 4) * 0.42;
        painter.setPen(Qt::NoPen); painter.setBrush(color);
        for (int bit = 0; bit < 8; ++bit)
            if ((code - 0x2800) & (1 << bit))
                painter.drawEllipse(QPointF(x + (column[bit] + 0.5) * w / 2, y + (row[bit] + 0.5) * h / 4), radius, radius);
        painter.setBrush(Qt::NoBrush);
        return true;
    }
    if (code < 0x2580 || code > 0x259F) return false;
    auto fill = [&](double fx, double fy, double fw, double fh, double alpha = 1) {
        QColor c = color; c.setAlphaF(c.alphaF() * alpha);
        painter.fillRect(QRectF(x + fx * w, y + fy * h, fw * w, fh * h), c);
    };
    if (code == 0x2580) fill(0, 0, 1, .5);
    else if (code <= 0x2588) fill(0, 1 - (code - 0x2580) / 8.0, 1, (code - 0x2580) / 8.0);      // ▁..█
    else if (code <= 0x258F) fill(0, 0, (0x2590 - code) / 8.0, 1);                               // ▉..▏
    else if (code == 0x2590) fill(.5, 0, .5, 1);
    else if (code <= 0x2593) fill(0, 0, 1, 1, (code - 0x2590) / 4.0);                            // ░▒▓
    else if (code == 0x2594) fill(0, 0, 1, 1 / 8.0);
    else if (code == 0x2595) fill(7 / 8.0, 0, 1 / 8.0, 1);
    else {
        // Quadrants ▖..▟ as bits: upper-left 1, upper-right 2, lower-left 4, lower-right 8.
        static const int quadrants[] = {4, 8, 1, 13, 9, 7, 11, 2, 6, 14};
        int bits = quadrants[code - 0x2596];
        if (bits & 1) fill(0, 0, .5, .5);
        if (bits & 2) fill(.5, 0, .5, .5);
        if (bits & 4) fill(0, .5, .5, .5);
        if (bits & 8) fill(.5, .5, .5, .5);
    }
    return true;
}

// A picture as half-block art for LogoScene: each character holds two pixels
// (▀ top, ▄ bottom, █ both), dithered (Floyd–Steinberg) around the image's
// mean brightness. Bright pixels are drawn; transparent ones never are. At
// most 160 columns × 40 rows, keeping the picture's proportions.
inline QStringList imageToBlocks(const QImage &source) {
    if (source.isNull() || source.width() < 1 || source.height() < 1) return {};
    int columns = 160, rows = std::max(1, int(std::ceil(columns * double(source.height()) / source.width() / 2)));
    if (rows > 40) { rows = 40; columns = std::max(1, int(rows * 2.0 * source.width() / source.height())); }
    QImage small = source.convertToFormat(QImage::Format_ARGB32).scaled(columns, rows * 2, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
    QVector<double> gray(qsizetype(columns) * rows * 2), alpha(qsizetype(columns) * rows * 2);
    double sum = 0;
    for (int y = 0; y < rows * 2; ++y)
        for (int x = 0; x < columns; ++x) {
            QRgb pixel = small.pixel(x, y);
            gray[y * columns + x] = qGray(pixel) / 255.0; alpha[y * columns + x] = qAlpha(pixel) / 255.0;
            sum += gray[y * columns + x];
        }
    double threshold = sum / gray.size();
    QVector<bool> on(gray.size());
    for (int y = 0; y < rows * 2; ++y)
        for (int x = 0; x < columns; ++x) {
            int i = y * columns + x;
            double value = std::clamp(gray[i], 0.0, 1.0);
            on[i] = alpha[i] >= 0.5 && value > threshold;
            double error = value - (value > threshold ? 1.0 : 0.0);
            if (x + 1 < columns) gray[i + 1] += error * 7 / 16;
            if (y + 1 < rows * 2) {
                if (x > 0) gray[i + columns - 1] += error * 3 / 16;
                gray[i + columns] += error * 5 / 16;
                if (x + 1 < columns) gray[i + columns + 1] += error * 1 / 16;
            }
        }
    QStringList lines;
    for (int r = 0; r < rows; ++r) {
        QString line;
        for (int x = 0; x < columns; ++x) {
            bool top = on[(r * 2) * columns + x], bottom = on[(r * 2 + 1) * columns + x];
            line += top && bottom ? QChar(0x2588) : top ? QChar(0x2580) : bottom ? QChar(0x2584) : QChar(' ');
        }
        lines << line;
    }
    return lines;
}

// A picture as braille art (2×4 dots per character): finer than half blocks.
// Dots are set where the picture is bright and opaque, around its mean
// brightness; when more than half of the dots would be set, the image is a
// light background with a dark subject, so the choice is inverted. At most
// 160 columns × 40 rows.
inline QStringList imageToBraille(const QImage &source) {
    if (source.isNull() || source.width() < 1 || source.height() < 1) return {};
    int columns = 160, rows = std::max(1, int(std::ceil(columns * double(source.height()) / source.width() / 2)));
    if (rows > 40) { rows = 40; columns = std::max(1, int(rows * 2.0 * source.width() / source.height())); }
    QImage small = source.convertToFormat(QImage::Format_ARGB32).scaled(columns * 2, rows * 4, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
    const int dots = columns * 2 * rows * 4;
    QVector<double> gray(dots); QVector<bool> opaque(dots);
    double sum = 0;
    for (int y = 0; y < rows * 4; ++y)
        for (int x = 0; x < columns * 2; ++x) {
            QRgb pixel = small.pixel(x, y);
            gray[y * columns * 2 + x] = qGray(pixel) / 255.0; opaque[y * columns * 2 + x] = qAlpha(pixel) >= 128;
            sum += gray[y * columns * 2 + x];
        }
    double threshold = sum / dots;
    int lit = 0;
    for (int i = 0; i < dots; ++i) if (opaque[i] && gray[i] > threshold) ++lit;
    bool invert = lit > dots / 2;
    QStringList lines;
    static const int bitOf[4][2] = {{0, 3}, {1, 4}, {2, 5}, {6, 7}};
    for (int r = 0; r < rows; ++r) {
        QString line;
        for (int c = 0; c < columns; ++c) {
            int bits = 0;
            for (int dy = 0; dy < 4; ++dy)
                for (int dx = 0; dx < 2; ++dx) {
                    int i = (r * 4 + dy) * columns * 2 + c * 2 + dx;
                    bool set = opaque[i] && ((gray[i] > threshold) != invert);
                    if (set) bits |= 1 << bitOf[dy][dx];
                }
            line += bits ? QChar(0x2800 + bits) : QChar(' ');
        }
        lines << line;
    }
    return lines;
}

// Falling glyph columns across the whole 1280×480 screen.
class MatrixRain {
public:
    static constexpr int trail = 14;
    static constexpr double cellWidth = 20, cellHeight = 24;
    // 64 × 20 cells fill the 1280×480 screen; 24 × 54 the portrait one.
    explicit MatrixRain(int columnCount = 64, int rowCount = 20)
        : columns(columnCount), rows(rowCount), heads(columnCount), speeds(columnCount),
          cells(qsizetype(columnCount) * rowCount) {
        for (QChar &cell : cells) cell = glyph(random());
        for (int i = 0; i < columns; ++i) reset(i, true);
        // Start mid-fall, so the first frame and previews are already full.
        for (int i = 0; i < 40; ++i) step(0.125);
    }
    // Advances by real time, so the rain falls at the same speed at any FPS
    // (speeds are rows per second).
    void step(double seconds) {
        changes += seconds * 8 * columns;
        for (int i = 0; i < columns; ++i) {
            heads[i] += speeds[i] * seconds;
            if (heads[i] - trail > rows) reset(i, false);
        }
        for (; changes >= 1; changes -= 1) cells[qsizetype(random() % columns) * rows + random() % rows] = glyph(random());
    }
    void draw(QPainter &painter, const QString &family, const QColor &head, const QColor &tail) const {
        QFont font(family); font.setPixelSize(20); font.setBold(true); painter.setFont(font);
        // Glyphs slide by pixels (not whole rows), so the fall looks smooth.
        for (int i = 0; i < columns; ++i)
            for (int k = 0; k < trail; ++k) {
                double y = (heads[i] - k) * cellHeight;
                int row = int(std::floor(heads[i] - k));
                if (row < 0 || row >= rows) continue;
                QColor color = k == 0 ? head : tail;
                if (k) color.setAlphaF(0.9 * (1 - double(k) / trail));
                painter.setPen(color);
                painter.drawText(QRectF(i * cellWidth, y, cellWidth, cellHeight), Qt::AlignCenter, QString(cells[qsizetype(i) * rows + row]));
            }
    }
private:
    int columns, rows;
    QVector<double> heads, speeds;
    QVector<QChar> cells;
    double changes = 0;
    static quint32 random() { return QRandomGenerator::global()->generate(); }
    void reset(int i, bool anywhere) {
        heads[i] = anywhere ? -double(random() % (rows * 2)) : -double(random() % rows);
        speeds[i] = 2.8 + (random() % 100) / 100.0 * 5.2;  // 2.8–8 rows a second
    }
};

// Text art that assembles with a different effect each cycle (decrypt, rain,
// wipe, scatter, beams, spotlight, slide, spiral, sparkle, burn), then holds.
// It shows the swayshell art, the live metric rows or the user's picture.
class LogoScene {
public:
    enum Effect { Decrypt, Rain, Wipe, Scatter, Beams, Spotlight, Slide, Spiral, Sparkle, Burn, EffectCount };
    static constexpr double revealSeconds = 4, holdSeconds = 4;
    // Built-in swayshell art (plain ASCII, so any monospace font draws it).
    static QStringList defaultArt() {
        return {
            QStringLiteral(" ____                         _          _ _ "),
            QStringLiteral("/ ___|_      ____ _ _   _ ___| |__   ___| | |"),
            QStringLiteral("\\___ \\ \\ /\\ / / _` | | | / __| '_ \\ / _ \\ | |"),
            QStringLiteral(" ___) \\ V  V / (_| | |_| \\__ \\ | | |  __/ | |"),
            QStringLiteral("|____/ \\_/\\_/ \\__,_|\\__, |___/_| |_|\\___|_|_|"),
            QStringLiteral("                    |___/                    ")};
    }
    QStringList lines = defaultArt();
    // Plain text from the user's own art file: at most 16 KiB, 40 lines
    // of 160 columns; control characters are dropped. Missing or empty keeps
    // the previous art.
    void load(const QString &path) {
        QFile file(path);
        if (!file.open(QIODevice::ReadOnly)) return;
        QStringList next;
        for (QString line : QString::fromUtf8(file.read(16384)).split('\n')) {
            line.removeIf([](QChar c) { return c.category() == QChar::Other_Control || c.category() == QChar::Other_Format; });
            while (line.endsWith(' ')) line.chop(1);
            next << line.left(160);
        }
        while (!next.isEmpty() && next.first().isEmpty()) next.removeFirst();
        while (!next.isEmpty() && next.last().isEmpty()) next.removeLast();
        // Drop the margin every line shares on the left, so the art is centered.
        qsizetype indent = 160;
        for (const QString &line : next)
            if (!line.isEmpty()) { qsizetype spaces = 0; while (spaces < line.size() && line[spaces] == ' ') ++spaces; indent = std::min(indent, spaces); }
        for (QString &line : next) line = line.mid(indent);
        if (!next.isEmpty()) { lines = next.mid(0, 40); reroll(); }
    }
    void setSource(const QString &path) { source = path; load(path); }
    // Live text (metrics) instead of a file: keeps the current effect running.
    void setText(const QStringList &text) { if (!text.isEmpty()) lines = text; }
    void step(double seconds) {
        elapsed += seconds;
        if (elapsed < revealSeconds + holdSeconds) return;
        elapsed = 0;
        effect = Effect((effect + 1 + QRandomGenerator::global()->bounded(EffectCount - 1)) % EffectCount);
        if (!source.isEmpty()) load(source);
        reroll();
    }
    // settled: the finished logo (theme previews).
    void draw(QPainter &painter, const QRectF &area, const QString &family, const QColor &foreground,
              const QColor &accent, const QColor &muted, bool settled) const {
        int columns = 1;
        for (const QString &line : lines) columns = std::max(columns, int(line.size()));
        QFont font(family); font.setPixelSize(100);
        QFontMetricsF metrics(font);
        double ratio = metrics.horizontalAdvance('M') / 100.0;
        double size = std::min(area.height() / lines.size() / 1.15, area.width() / columns / std::max(0.1, ratio));
        font.setPixelSize(std::max(4, int(size)));
        double cell = std::max(1.0, QFontMetricsF(font).horizontalAdvance('M')), lineHeight = font.pixelSize() * 1.15;
        QPointF origin(area.center().x() - cell * columns / 2, area.center().y() - lineHeight * lines.size() / 2);
        painter.setFont(font);
        double t = settled ? revealSeconds + holdSeconds : elapsed;
        // Block rectangles must not be antialiased, or neighbours show seams.
        painter.setRenderHint(QPainter::Antialiasing, false);
        double span = columns + lines.size();
        for (int r = 0; r < lines.size(); ++r)
            for (int c = 0; c < lines[r].size(); ++c) {
                QChar ch = lines[r][c];
                if (ch.isSpace()) continue;
                int index = r * 160 + c;
                double s = seed(index, 0), s2 = seed(index, 1);
                QPointF target(origin.x() + c * cell, origin.y() + r * lineHeight), at = target;
                QColor color = foreground; QChar shown = ch; bool visible = true;
                switch (effect) {
                case Decrypt: {
                    double reveal = 0.4 + s * (revealSeconds - 1);
                    if (t < reveal) { shown = glyph(quint32(index * 7919 + int(t * 12) * 104729)); color = mix(muted, accent, t / reveal); }
                    else color = mix(accent, foreground, (t - reveal) / 0.6);
                    break;
                }
                case Rain: {
                    double progress = ease((t - (double(c) / columns * 1.6 + s * 0.8)) / 1.2);
                    visible = t > double(c) / columns * 1.6 + s * 0.8;
                    at.setY(target.y() - (1 - progress) * (target.y() + lineHeight));
                    color = mix(accent, foreground, progress);
                    break;
                }
                case Wipe: {
                    double edge = (c + r) - t / (revealSeconds - 0.5) * span;
                    visible = edge <= 0;
                    color = mix(accent, foreground, -edge / 8);
                    break;
                }
                case Scatter: {
                    double progress = ease((t - s * 0.8) / 2.4);
                    QPointF from(s2 * 1280, seed(index, 2) * 480);
                    at = from + (target - from) * progress;
                    color = mix(muted, foreground, progress);
                    break;
                }
                case Beams: {
                    double beam = (t / (revealSeconds - 0.5) * 1.3 - double(r) / lines.size() * 0.3) * (columns + 12) - 6;
                    double distance = c - beam;
                    color = distance > 6 ? muted : distance > -6 ? mix(accent, foreground, -distance / 6) : foreground;
                    if (distance > 6) color.setAlphaF(0.45);
                    break;
                }
                case Spotlight: {
                    // A circle grows from the center; inside it the art is lit, outside dim.
                    double dx = (c - columns / 2.0) / std::max(1.0, columns / 2.0), dy = (r - lines.size() / 2.0) / std::max(1.0, lines.size() / 2.0);
                    double distance = std::hypot(dx, dy) / 1.5, radius = t / (revealSeconds - 0.5);
                    color = distance < radius ? mix(accent, foreground, (radius - distance) * 4) : muted;
                    if (distance >= radius) color.setAlphaF(0.35);
                    break;
                }
                case Slide: {
                    // Rows slide in from alternating sides.
                    double progress = ease((t - double(r) / lines.size() * 1.4) / 1.4);
                    at.setX(target.x() + (r % 2 ? 1 : -1) * (1 - progress) * 1280);
                    color = mix(accent, foreground, progress);
                    break;
                }
                case Spiral: {
                    // Characters appear along a spiral from the center out.
                    double dx = (c - columns / 2.0) / std::max(1.0, columns / 2.0), dy = (r - lines.size() / 2.0) / std::max(1.0, lines.size() / 2.0);
                    double order = std::hypot(dx, dy) / 1.5 + (std::atan2(dy, dx) + M_PI) / (2 * M_PI) * 0.25;
                    double edge = order - t / (revealSeconds - 0.5) * 1.25;
                    visible = edge <= 0;
                    color = mix(accent, foreground, -edge * 6);
                    break;
                }
                case Sparkle: {
                    // Characters pop in at random moments and flash for an instant.
                    double moment = s * (revealSeconds - 1);
                    visible = t >= moment;
                    color = mix(accent, foreground, (t - moment) / 0.5);
                    break;
                }
                case Burn: {
                    // A line of fire rises from the bottom, leaving the art behind it.
                    double height = 1 - double(r) / std::max<int>(1, lines.size() - 1);
                    double edge = height - t / (revealSeconds - 0.5) * 1.3 + s * 0.15;
                    visible = edge <= 0;
                    color = mix(accent, foreground, -edge * 5);
                    break;
                }
                default: break;
                }
                if (!visible) continue;
                QRectF box(at.x(), at.y(), cell, lineHeight);
                if (drawBlock(painter, box, shown, color)) continue;
                painter.setPen(color);
                painter.drawText(box.adjusted(0, 0, cell * .05, 0), Qt::AlignLeft | Qt::AlignVCenter, QString(shown));
            }
        painter.setRenderHint(QPainter::Antialiasing, true);
    }
    Effect currentEffect() const { return effect; }
    // True while the art is assembling; false while it holds still.
    bool animating() const { return elapsed < revealSeconds; }
private:
    QString source;
    Effect effect = Decrypt;
    double elapsed = 0;
    quint32 salt = 1;
    void reroll() { salt = QRandomGenerator::global()->generate() | 1; }
    // Stable per-character randomness in [0, 1) for this cycle.
    double seed(int index, int lane) const {
        quint32 x = quint32(index) * 2654435761u ^ (salt + quint32(lane) * 0x9e3779b9u);
        x ^= x >> 16; x *= 0x7feb352du; x ^= x >> 15; x *= 0x846ca68bu; x ^= x >> 16;
        return (x & 0xffffff) / double(0x1000000);
    }
};

}  // namespace scenes
