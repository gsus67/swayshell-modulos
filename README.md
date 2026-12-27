# Módulos de swayshell

Un solo repositorio para varios módulos externos de swayshell, una carpeta por módulo. Los
módulos normales están en la raíz (por ejemplo `rgb/` y `thermalright-lcd/`); los controladores
nuevos de hardware van en `drivers/`:

    <id-del-modulo>/
        module.json
        ...
    drivers/
        <id-del-driver>/
            module.json
            ...

Controladores disponibles:

- `drivers/driver-lcd-cyberpowerpc`: driver LCD del disipador CyberPowerPC (cooler LCD, USB 5131:2007).
  Su manifiesto declara `"kind": "driver"`, así que requiere swayshell 0.1.122 o posterior
  (las versiones anteriores rechazan la clave).

El formato del manifiesto y la autorización están descritos en `docs/MODULOS-EXTERNOS.md` de swayshell.

## Instalar un módulo

    git clone <URL de este repositorio> swayshell-modulos
    swayshellctl module install ./swayshell-modulos/<id-del-modulo>
    swayshellctl module trust <id-del-modulo>
    swayshellctl enable <id-del-modulo>

Para un controlador, la ruta incluye `drivers/`; el id que se autoriza y se habilita es el de la
carpeta del driver, sin `drivers/`:

    swayshellctl module install ./swayshell-modulos/drivers/driver-lcd-cyberpowerpc
    swayshellctl module trust driver-lcd-cyberpowerpc
    swayshellctl enable driver-lcd-cyberpowerpc

Instalado así, para actualizarlo se hace `git pull` y se vuelve a instalar.
