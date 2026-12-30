import QtQuick
import QtTest
import Quickshell.Io
import qs.core

// Ciclo de vida real de Panel.qml en el motor QML, con Quickshell.Io y qs.core
// sustituidos por tests/qml/stubs: ningún proceso real se lanza. Lo que se
// demuestra: sin panel no hay sondeo, el panel abierto lee el estado cada 2 s,
// y destruido (o con `alive` en falso) no queda nada en marcha.
TestCase {
    id: test
    name: "PanelLifecycle"

    property var component: null

    function init() {
        Probe.reset();
        component = Qt.createComponent(Qt.resolvedUrl("../../Panel.qml"));
        if (component.status !== Component.Ready)
            fail("Panel.qml no carga: " + component.errorString());
    }

    function open() {
        const panel = component.createObject(test, { settings: ({}), screen: null, services: ({}) });
        verify(panel !== null, "el panel no se pudo crear");
        return panel;
    }

    function polls() {
        return Probe.count("cmd status");
    }

    function close(panel) {
        panel.destroy();
        // destroy() es diferido: se deja correr el bucle de eventos.
        wait(100);
    }

    function test_nothing_runs_without_a_panel() {
        wait(2500);
        compare(Probe.started.length, 0);
    }

    function test_open_panel_reads_at_once_and_every_two_seconds() {
        const panel = open();
        compare(panel.alive, true);
        wait(200);
        compare(polls(), 1);
        wait(2300);
        verify(polls() >= 2, "el temporizador de 2 s no sondeó: " + polls());
        close(panel);
    }

    function test_destroyed_panel_leaves_nothing_running() {
        const panel = open();
        wait(300);
        close(panel);
        const after = Probe.started.length;
        wait(4500);
        compare(Probe.started.length, after, "algo siguió lanzando órdenes tras destruir el panel");
    }

    function test_not_alive_panel_does_not_poll() {
        const panel = open();
        wait(300);
        panel.alive = false;
        const before = Probe.started.length;
        wait(4500);
        compare(Probe.started.length, before, "el sondeo no depende de alive");
        close(panel);
    }

    function test_reopening_creates_one_poller_not_two() {
        close(open());
        Probe.reset();
        const panel = open();
        wait(4300);
        // Lectura inicial + una cada 2 s (dos en 4,3 s); dos sondeadores darían el doble.
        verify(polls() >= 2 && polls() <= 4, "sondeos tras reabrir: " + polls());
        close(panel);
    }

    // Busca en el árbol de elementos del panel un botón por su texto.
    function findButton(item, label) {
        if (item.label === label && item.clicked !== undefined)
            return item;
        const kids = item.children ?? [];
        for (let i = 0; i < kids.length; ++i) {
            const found = findButton(kids[i], label);
            if (found)
                return found;
        }
        return null;
    }

    // Diálogo (sustituto de FileDialog) cuyo filtro contiene ese fragmento.
    function dialogWith(fragment) {
        return Probe.dialogs.find(d => d && d.nameFilters.length > 0 && d.nameFilters[0].indexOf(fragment) >= 0);
    }

    function test_panel_exposes_whether_a_file_dialog_is_open() {
        const panel = open();
        compare(panel.fileDialogOpen, false);
        compare(Probe.dialogs.length, 2, "el panel debe crear sus dos diálogos de archivos con el sustituto de FileDialog");
        const theme = dialogWith("*.json");
        const picture = dialogWith("*.svg");
        verify(theme && picture && theme !== picture, "no se encontraron los diálogos de tema e imagen");
        // Los formatos que ofrece el selector de imágenes son los que declara module.json (qt6-qtimageformats y qt6-qtsvg).
        verify(picture.nameFilters[0].indexOf("*.webp") >= 0, "el selector de imágenes no ofrece WebP");
        verify(picture.nameFilters[0].indexOf("*.svg") >= 0, "el selector de imágenes no ofrece SVG");
        const themeButton = findButton(panel, panel.tr("Importar tema"));
        const pictureButton = findButton(panel, panel.tr("Imagen en bloques (Picture FX)"));
        verify(themeButton !== null && pictureButton !== null, "faltan los botones que abren los diálogos");

        // Abrir el de temas: pasa a true, y a false al cerrarlo (cancelando).
        themeButton.clicked();
        compare(theme.visible, true);
        compare(panel.fileDialogOpen, true);
        theme.reject();
        compare(theme.visible, false);
        compare(panel.fileDialogOpen, false);

        // Lo mismo con el de imágenes, sin que el de temas cuente.
        pictureButton.clicked();
        compare(picture.visible, true);
        compare(theme.visible, false);
        compare(panel.fileDialogOpen, true);
        picture.close();
        compare(panel.fileDialogOpen, false);

        // Aceptar cierra el diálogo y envía la orden con la ruta elegida.
        themeButton.clicked();
        compare(panel.fileDialogOpen, true);
        theme.accept();
        compare(panel.fileDialogOpen, false);
        tryVerify(() => Probe.count("cmd import-theme /no-existe/elegido.json") === 1, 2000);
        pictureButton.clicked();
        picture.accept();
        compare(panel.fileDialogOpen, false);
        tryVerify(() => Probe.count("cmd picture /no-existe/elegido.json") === 1, 2000);
        close(panel);
    }

    // Busca en el árbol de elementos el primero que cumpla `matches`.
    function findItem(item, matches) {
        if (matches(item))
            return item;
        const kids = item.children ?? [];
        for (let i = 0; i < kids.length; ++i) {
            const found = findItem(kids[i], matches);
            if (found)
                return found;
        }
        return null;
    }

    function test_every_command_runs_isolated_python_from_the_module() {
        const panel = open();
        wait(300);
        verify(Probe.started.length >= 2, "el panel debe leer el estado y el sistema al abrirse");
        const expected = "/usr/bin/python3 -I -B " + panel.moduleDir + "/bin/thermalright_lcd.py ";
        for (const line of Probe.started)
            verify(line.startsWith(expected), "orden que no es Python aislado del módulo: " + line);
        close(panel);
    }

    function openRunner() {
        const runnerComponent = Qt.createComponent(Qt.resolvedUrl("../../TrRunner.qml"));
        if (runnerComponent.status !== Component.Ready)
            fail("TrRunner.qml no carga: " + runnerComponent.errorString());
        const runner = runnerComponent.createObject(test, { moduleDir: "/modulo" });
        verify(runner !== null, "el ejecutor no se pudo crear");
        return runner;
    }

    function test_runner_starts_nothing_by_itself_and_runs_one_command_at_a_time() {
        const runner = openRunner();
        wait(100);
        compare(Probe.started.length, 0, "el ejecutor lanzó algo sin que se lo pidieran");
        compare(runner.busy, false);
        const done = [];
        runner.finished.connect((tag, result) => done.push(tag));
        runner.run("cmd:a", ["cmd", "a"]);
        runner.run("cmd:b", ["cmd", "b"]);
        compare(Probe.started.length, 1, "la segunda orden debe esperar a que termine la primera");
        compare(runner.queue.length, 1);
        tryVerify(() => done.length === 2, 2000);
        compare(done, ["cmd:a", "cmd:b"]);
        compare(Probe.started.length, 2);
        verify(Probe.started[0].endsWith(" cmd a") && Probe.started[1].endsWith(" cmd b"), "orden o secuencia distinta de la pedida");
        compare(runner.busy, false);
        runner.destroy();
    }

    function test_runner_keeps_one_pending_read_per_tag() {
        const runner = openRunner();
        runner.run("cmd:a", ["cmd", "a"]);
        runner.run("poll:status", ["cmd", "status"]);
        runner.run("poll:status", ["cmd", "status"]);
        compare(runner.queue.length, 1, "las lecturas repetidas no deben acumularse");
        runner.run("cmd:b", ["cmd", "b"]);
        compare(runner.queue.length, 2, "las órdenes del usuario no se descartan");
        tryVerify(() => !runner.busy && runner.queue.length === 0, 2000);
        compare(Probe.count("cmd status"), 1);
        runner.destroy();
    }

    function test_brightness_is_sent_after_a_pause_and_the_control_follows_the_engine() {
        const panel = open();
        wait(300);
        const slider = findItem(panel, item => item.stepSize !== undefined && item.pressed !== undefined && item.to === 100);
        verify(slider !== null, "no se encontró el control de brillo");
        compare(Probe.count("cmd brightness"), 0, "no se envía brillo sin un gesto del usuario");
        // El control sigue al valor del motor...
        panel.st = { ok: true, state: { brightness: 40 } };
        compare(slider.value, 40);
        // ...salvo cuando hay un envío pendiente: una lectura intermedia no lo devuelve al valor antiguo.
        slider.value = 70;
        slider.moved();
        panel.st = { ok: true, state: { brightness: 41 } };
        compare(slider.value, 70);
        tryVerify(() => Probe.count("cmd brightness 70") === 1, 2000);
        compare(Probe.count("cmd brightness"), 1, "un solo envío por gesto");
        close(panel);
    }

    function test_palette_is_pushed_once_with_hexadecimal_colors() {
        Probe.reply = "{\"ok\":true}";
        const panel = open();
        const marker = "cmd palette ";
        tryVerify(() => Probe.count(marker) === 1, 2000);
        const line = Probe.started.find(entry => entry.indexOf(marker) >= 0);
        const data = JSON.parse(line.substring(line.indexOf(marker) + marker.length));
        compare(data.name, "prueba");
        compare(data.font, "monospace");
        compare(data.background, "#111111");
        compare(data.foreground, "#dddddd");
        compare(data.accent, "#3366cc");
        compare(data.muted, "#777777");
        compare(data.green, "#33cc66");
        wait(2500);
        compare(Probe.count(marker), 1, "la paleta debe enviarse una sola vez");
        close(panel);
    }

    function test_udev_command_is_shown_exactly_as_the_module_gave_it() {
        const panel = open();
        wait(300);
        const given = "'/ruta con espacios/install-udev.sh'";
        panel.sys = { udevCommand: given };
        const field = findItem(panel, item => item.readOnly === true && item.selectByMouse === true);
        verify(field !== null, "no se encontró el campo de la orden udev");
        compare(field.text, given);
        compare(field.textFormat, TextEdit.PlainText);
        close(panel);
    }

    // ¿Hay en el árbol de objetos algún Timer (cualquier objeto con interval y triggeredOnStart)?
    function hasTimer(object) {
        if (!object)
            return false;
        if (object.interval !== undefined && object.triggeredOnStart !== undefined)
            return true;
        const kids = object.data ?? [];
        for (let i = 0; i < kids.length; ++i) {
            if (hasTimer(kids[i]))
                return true;
        }
        return false;
    }

    function widgetProperties() {
        return { settings: ({}), screen: null, services: ({}) };
    }

    function createFrom(file, properties) {
        const made = Qt.createComponent(Qt.resolvedUrl("../../" + file));
        if (made.status !== Component.Ready)
            fail(file + " no carga: " + made.errorString());
        const object = made.createObject(test, properties);
        verify(object !== null, file + " no se pudo crear");
        return object;
    }

    function test_widget_loads_and_starts_nothing() {
        const widget = createFrom("Widget.qml", widgetProperties());
        // Más de 2 s: el intervalo del sondeo del panel; un Timer o un Process del widget se notaría.
        wait(2600);
        compare(Probe.started.length, 0, "el widget lanzó una orden al cargarse: " + Probe.started.join(" | "));
        compare(Probe.processes, 0, "el widget creó un Process");
        compare(Probe.fileViews, 0, "el widget creó un FileView");
        verify(!hasTimer(widget), "el widget declara un Timer");
        compare(widget.icon, "\udb80\ude10");
        Icons.useNerd = false;
        compare(widget.icon, Icons.glyph("system"));
        Icons.useNerd = true;
        compare(widget.icon, "\udb80\ude10");
        compare(widget.tooltip, "Pantalla Thermalright");
        widget.destroy();
        wait(100);
    }

    function test_widget_tooltip_follows_the_selected_language() {
        const widget = createFrom("Widget.qml", widgetProperties());
        compare(widget.tooltip, "Pantalla Thermalright");
        I18n.selectedLanguage = "en";
        compare(widget.tooltip, "Thermalright screen");
        I18n.selectedLanguage = "es";
        compare(widget.tooltip, "Pantalla Thermalright");
        widget.destroy();
        wait(100);
    }

    // Todas las piezas visuales del módulo salvo el panel y el ejecutor: cargadas en el
    // motor real no crean procesos ni lecturas de archivo ni temporizadores, y no lanzan
    // ninguna orden. Solo Panel.qml y TrRunner.qml (que lleva el proceso) pueden hacerlo.
    function test_parts_other_than_panel_and_runner_never_start_anything() {
        const files = ["Widget.qml", "TrButton.qml", "TrRow.qml", "TrText.qml", "TrPage.qml"];
        for (const file of files) {
            const properties = file === "Widget.qml" ? widgetProperties() : {};
            const part = createFrom(file, properties);
            wait(2300);
            compare(Probe.started.length, 0, file + " lanzó una orden");
            compare(Probe.processes, 0, file + " creó un Process");
            compare(Probe.fileViews, 0, file + " creó un FileView");
            verify(!hasTimer(part), file + " declara un Timer");
            part.destroy();
        }
        wait(100);
    }
}
