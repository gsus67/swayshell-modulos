# Seguridad

- Todo se ejecuta como el usuario. El único paso privilegiado es
  `scripts/install-udev.sh` (regla udev `uaccess`), que se lanza a mano una vez
  y usa `/usr/bin/sudo --` solo para instalar o quitar esa regla.
- El motor escucha en un socket local de `$XDG_RUNTIME_DIR` (modo de usuario)
  con peticiones JSON de una línea y tamaño acotado; no abre puertos de red.
- La unidad de usuario confina el motor: `NoNewPrivileges`, `PrivateTmp`,
  `ProtectSystem=strict`, `ProtectHome=read-only` (solo escribe en su carpeta
  de estado y en `%t`, donde vive el socket), `LockPersonality` y
  `RestrictAddressFamilies=AF_UNIX AF_NETLINK`. `AF_NETLINK` se deja porque
  libusb lo usa para detectar la conexión del dispositivo; no se abre ningún
  socket de red.
- Compilar el motor es una acción explícita: un bloqueo sobre la carpeta de
  caché impide dos compilaciones a la vez, el binario nuevo debe pasar su
  autocomprobación (`--self-test`) antes de instalarse y el sello se escribe
  de forma atómica después del binario.
- Un segundo motor no roba el socket del que ya está en marcha.
- No hay telemetría ni conexiones de red.
- El módulo no escribe en su copia instalada: el motor compilado va a
  `~/.cache/swayshell/thermalright-lcd/` y el estado a
  `~/.local/state/thermalright-lcd/`. Se usa `python3 -I -B`.
- Los temas JSON y las imágenes importadas se validan (tamaño, esquema,
  resolución y rutas dentro de la carpeta del tema); las imágenes no se copian,
  solo su conversión a bloques.
- Los textos mostrados en el panel son siempre texto plano.

Para informar de un problema, abre una incidencia en el repositorio del módulo
sin adjuntar datos personales.
