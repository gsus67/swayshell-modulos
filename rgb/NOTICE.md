# Atribuciones

## Origen

Este módulo es una adaptación para swayshell del complemento de control RGB
original de **gsus** (gsus67), licenciado bajo **GPL-3.0-or-later**. Se
conserva el archivo `LICENSE` del original. De él proceden el diseño de
seguridad (descubrimiento sin ejecutar OpenRGB, activación por aparato,
exclusión de la pantalla LCD, servidor aislado en una caja de arena, escritura
solo si el aparato ofrece un modo «Static» con color, nunca en «Direct», y
verificación posterior) y el formato del
protocolo SDK que se reimplementa aquí en Python con la biblioteca estándar.
El motor en C++ del original no se incluye.

Los textos y nombres que en el original se refieren a otro sistema se han
sustituido por «swayshell».

## Programas externos (no incluidos)

El módulo no distribuye ni instala estos programas; los toma del sistema
(repositorios oficiales de Fedora):

- **OpenRGB** — GPL-2.0-or-later. Se ejecuta como proceso aparte y solo
  se habla con él por su protocolo SDK local, a través de un socket Unix.
- **bubblewrap** — LGPL-2.0-or-later. Aísla el servidor OpenRGB.
- **Corsair Web Hub** — servicio web de Corsair, ajeno a este módulo. Solo se
  abre en el navegador cuando se pulsa el botón correspondiente.

Las marcas y nombres de producto pertenecen a sus propietarios.
