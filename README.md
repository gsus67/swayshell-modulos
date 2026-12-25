# Módulos de swayshell

Un solo repositorio para varios módulos externos de swayshell, una carpeta por módulo:

    <id-del-modulo>/
        module.json
        ...

El formato del manifiesto y la autorización están descritos en `docs/MODULOS-EXTERNOS.md` de swayshell.

## Instalar un módulo

    git clone <URL de este repositorio> swayshell-modulos
    swayshellctl module install ./swayshell-modulos/<id-del-modulo>
    swayshellctl module trust <id-del-modulo>
    swayshellctl enable <id-del-modulo>

Instalado así, para actualizarlo se hace `git pull` y se vuelve a instalar.
