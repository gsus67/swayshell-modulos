.pragma library

// Textos del módulo. El bloque `messages` es JSON estricto: las pruebas lo leen
// y exigen las mismas claves en es y en en.
const messages = {
  "es": {
    "widget.open": "Iluminación RGB",
    "panel.title": "Iluminación RGB",
    "panel.starting": "Iniciando el servidor de OpenRGB…",
    "panel.stopped": "El servidor de OpenRGB está detenido.",
    "panel.restart": "Volver a iniciar",
    "panel.devices": "Aparatos",
    "panel.noDevices": "No se ha detectado ningún aparato compatible.",
    "panel.noDevicesHint": "Conecta un aparato compatible con OpenRGB y pulsa «Buscar de nuevo».",
    "panel.rescan": "Buscar de nuevo",
    "panel.enableAll": "Habilitar todos",
    "panel.disableAll": "Deshabilitar todos",
    "panel.enableDevice": "Controlar {name}",
    "panel.noneEnabled": "Habilita al menos un aparato para controlar su iluminación.",
    "panel.selected": "Aparato seleccionado",
    "panel.mode": "Modo",
    "panel.color": "Color",
    "panel.hex": "Color en hexadecimal",
    "panel.hue": "Tono",
    "panel.saturation": "Saturación",
    "panel.value": "Luminosidad",
    "panel.preset": "Color {color}",
    "panel.brightness": "Brillo",
    "panel.brightnessEmulated": "Brillo (aproximado con el color)",
    "panel.speed": "Velocidad",
    "panel.random": "Colores aleatorios",
    "panel.apply": "Aplicar",
    "panel.applying": "Aplicando…",
    "panel.applied": "Cambios aplicados.",
    "panel.noColorState": "El color actual no es uniforme; elige uno para aplicarlo.",
    "panel.readOnly": "Este aparato solo se puede consultar.",
    "panel.reason.unknown_usb": "No se puede identificar el aparato USB.",
    "panel.reason.not_enabled": "Habilítalo en la lista para controlarlo.",
    "panel.reason.not_unique": "Hay varios aparatos iguales sin número de serie; no se controlan.",
    "panel.reason.no_static": "El aparato no ofrece un modo estático con color.",
    "panel.requirements": "Faltan paquetes: instala {packages} desde los repositorios oficiales.",
    "panel.lcdNote": "Las pantallas LCD USB nunca se gestionan desde aquí.",
    "panel.idleNote": "El servidor se detiene al cerrar el panel o tras dos minutos sin uso.",
    "panel.corsair.title": "Teclado Corsair",
    "panel.corsair.hint": "Se configura con el Web Hub de Corsair en el navegador. El permiso WebHID (regla udev con uaccess) da acceso directo al teclado a todos los procesos de tu sesión, no solo al navegador.",
    "panel.corsair.open": "Abrir el Web Hub de Corsair",
    "panel.corsair.present": "Teclado Corsair detectado.",
    "panel.corsair.absent": "No se detecta ningún teclado Corsair.",
    "panel.corsair.rule": "Permiso WebHID instalado.",
    "panel.corsair.noRule": "Falta el permiso WebHID: ejecuta una vez install-corsair-webhid.sh.",
    "err.generic": "No se pudo completar la operación.",
    "err.no_home": "No se encuentra la carpeta personal.",
    "err.no_runtime": "No hay carpeta de ejecución de la sesión.",
    "err.unsafe_directory": "Una carpeta del módulo no es segura.",
    "err.unsafe_file": "Un archivo del módulo no es seguro.",
    "err.invalid_file": "La lista de aparatos habilitados no es válida.",
    "err.too_large": "Hay demasiados datos guardados.",
    "err.busy": "Ya hay otro servidor de OpenRGB del módulo en marcha.",
    "err.key_busy": "Otro proceso está preparando la clave de identidad; inténtalo de nuevo.",
    "err.no_devices": "No hay aparatos habilitados y conectados.",
    "err.missing_requirements": "Faltan openrgb, bubblewrap o setpriv (util-linux).",
    "err.port_busy": "Algo escucha ya en el socket del servidor RGB.",
    "err.server_failed": "El servidor de OpenRGB no ha arrancado.",
    "err.server_stopped": "El servidor de OpenRGB no está en marcha.",
    "err.protocol": "OpenRGB respondió algo inesperado.",
    "err.timeout": "OpenRGB no ha respondido a tiempo.",
    "err.list_changed": "La lista de aparatos ha cambiado; busca de nuevo.",
    "err.bad_request": "Petición no válida.",
    "err.unknown_device": "El aparato ya no está disponible.",
    "err.not_unique": "El aparato no se puede identificar sin ambigüedad.",
    "err.blocked": "Este aparato no se puede modificar.",
    "err.bad_mode": "Modo no disponible en este aparato.",
    "err.unsupported_parameter": "El modo elegido no admite ese ajuste.",
    "err.color_required": "Elige un color para cambiar el brillo en este modo.",
    "err.write_failed": "El aparato no aplicó el cambio.",
    "err.io_error": "Error de lectura o escritura.",
    "err.parse": "Respuesta ilegible del módulo.",
    "err.start_failed": "No se pudo lanzar el proceso.",
    "err.killed": "Una señal terminó el proceso del módulo (p. ej. falta de memoria).",
    "err.no_response": "El módulo terminó sin dar ninguna respuesta.",
    "err.internal": "Fallo interno inesperado del módulo."
  },
  "en": {
    "widget.open": "RGB lighting",
    "panel.title": "RGB lighting",
    "panel.starting": "Starting the OpenRGB server…",
    "panel.stopped": "The OpenRGB server is stopped.",
    "panel.restart": "Start again",
    "panel.devices": "Devices",
    "panel.noDevices": "No compatible device was detected.",
    "panel.noDevicesHint": "Plug in a device supported by OpenRGB and press “Scan again”.",
    "panel.rescan": "Scan again",
    "panel.enableAll": "Enable all",
    "panel.disableAll": "Disable all",
    "panel.enableDevice": "Control {name}",
    "panel.noneEnabled": "Enable at least one device to control its lighting.",
    "panel.selected": "Selected device",
    "panel.mode": "Mode",
    "panel.color": "Color",
    "panel.hex": "Color as hexadecimal",
    "panel.hue": "Hue",
    "panel.saturation": "Saturation",
    "panel.value": "Lightness",
    "panel.preset": "Color {color}",
    "panel.brightness": "Brightness",
    "panel.brightnessEmulated": "Brightness (approximated with color)",
    "panel.speed": "Speed",
    "panel.random": "Random colors",
    "panel.apply": "Apply",
    "panel.applying": "Applying…",
    "panel.applied": "Changes applied.",
    "panel.noColorState": "The current color is not uniform; pick one to apply it.",
    "panel.readOnly": "This device can only be read.",
    "panel.reason.unknown_usb": "The USB device cannot be identified.",
    "panel.reason.not_enabled": "Enable it in the list to control it.",
    "panel.reason.not_unique": "Several identical devices without a serial number; they are not controlled.",
    "panel.reason.no_static": "The device offers no static mode with color.",
    "panel.requirements": "Missing packages: install {packages} from the official repositories.",
    "panel.lcdNote": "USB LCD displays are never managed from here.",
    "panel.idleNote": "The server stops when the panel closes or after two idle minutes.",
    "panel.corsair.title": "Corsair keyboard",
    "panel.corsair.hint": "It is configured with Corsair's Web Hub in the browser. The WebHID permission (udev rule with uaccess) gives direct access to the keyboard to all processes of your session, not only the browser.",
    "panel.corsair.open": "Open Corsair Web Hub",
    "panel.corsair.present": "Corsair keyboard detected.",
    "panel.corsair.absent": "No Corsair keyboard detected.",
    "panel.corsair.rule": "WebHID permission installed.",
    "panel.corsair.noRule": "The WebHID permission is missing: run install-corsair-webhid.sh once.",
    "err.generic": "The operation could not be completed.",
    "err.no_home": "The home folder was not found.",
    "err.no_runtime": "There is no session runtime folder.",
    "err.unsafe_directory": "A module folder is not safe.",
    "err.unsafe_file": "A module file is not safe.",
    "err.invalid_file": "The list of enabled devices is not valid.",
    "err.too_large": "Too much data is stored.",
    "err.busy": "Another OpenRGB server of this module is already running.",
    "err.key_busy": "Another process is preparing the identity key; try again.",
    "err.no_devices": "There are no enabled, connected devices.",
    "err.missing_requirements": "openrgb, bubblewrap or setpriv (util-linux) is missing.",
    "err.port_busy": "Something is already listening on the RGB server socket.",
    "err.server_failed": "The OpenRGB server did not start.",
    "err.server_stopped": "The OpenRGB server is not running.",
    "err.protocol": "OpenRGB answered something unexpected.",
    "err.timeout": "OpenRGB did not answer in time.",
    "err.list_changed": "The device list changed; scan again.",
    "err.bad_request": "Invalid request.",
    "err.unknown_device": "The device is no longer available.",
    "err.not_unique": "The device cannot be identified unambiguously.",
    "err.blocked": "This device cannot be changed.",
    "err.bad_mode": "Mode not available on this device.",
    "err.unsupported_parameter": "The chosen mode does not support that setting.",
    "err.color_required": "Pick a color to change brightness in this mode.",
    "err.write_failed": "The device did not apply the change.",
    "err.io_error": "Read or write error.",
    "err.parse": "Unreadable answer from the module.",
    "err.start_failed": "The process could not be started.",
    "err.killed": "A signal ended the module process (e.g. out of memory).",
    "err.no_response": "The module finished without giving any answer.",
    "err.internal": "Unexpected internal failure of the module."
  }
};

function t(language, key, args) {
    const table = messages[language] || messages.en;
    let value = table[key];
    if (value === undefined)
        value = messages.en[key];
    if (value === undefined)
        return key;
    if (args) {
        // Una sola pasada: un valor de terceros (p. ej. el nombre de un aparato)
        // que contenga «{otro}» no se vuelve a sustituir.
        value = value.replace(/\{(\w+)\}/g, (found, name) =>
            Object.prototype.hasOwnProperty.call(args, name) ? String(args[name]) : found);
    }
    return value;
}

// Código de error de una orden cuyo proceso terminó sin dejar un resultado.
// `code`: código de salida real (>= 0), o -1 si no llegó a haber proceso que
// terminase; `killed`: lo mató una señal (falta de memoria, SIGSEGV, un kill
// ajeno), es decir, sí arrancó: no es un fallo de lanzamiento.
function silentFailure(code, killed) {
    if (killed)
        return "killed";
    return code >= 0 ? "no_response" : "start_failed";
}

function errorText(language, code) {
    const key = "err." + code;
    return t(language, messages.en[key] === undefined ? "err.generic" : key);
}

function reasonText(language, code) {
    const key = "panel.reason." + code;
    return messages.en[key] === undefined ? "" : t(language, key);
}
