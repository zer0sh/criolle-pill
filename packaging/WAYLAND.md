# Criolle Pill en Wayland e Hyprland

Lineamientos para usar el pill fuera de GNOME. **Estado:** GNOME (XWayland) está probado.
Hyprland y otros compositores con layer-shell tienen el código listo, pero **sin probar**.

## Cómo elige el modo

`gtk_window.py` decide al arrancar:

| Sesión | `gtk4-layer-shell` | Modo |
|---|---|---|
| Wayland | instalado | Wayland nativo, overlay con layer-shell |
| Wayland | no instalado (p. ej. GNOME) | XWayland y Xlib |
| X11 | — | X11 |

Para forzar un modo: `AI_CHAT_BACKEND=wayland` o `AI_CHAT_BACKEND=x11`.

- **GNOME/Mutter** no implementa layer-shell, así que en GNOME siempre usa XWayland.
- **Hyprland, Sway, niri, river y KDE Plasma 6** sí lo implementan, así que con la librería
  instalada usan el modo nativo.

## Checklist para Hyprland

1. **Layer-shell:**
   ```sh
   sudo apt install gir1.2-gtk4layershell-1.0 libgtk4-layer-shell0   # el gir no arrastra la librería
   ```
   Es opcional (el `.deb` solo lo sugiere, para no instalarlo en GNOME, donde no sirve). Sin esta librería el pill cae a XWayland, y
   Hyprland no respeta bien la posición ni el "siempre encima".

2. **Lanzarlo con GTK:** con Quickshell corriendo, `scripts/ai-chat-popup` abre el chat
   QML viejo (`quickshell/modules/aichat/AiChat.qml`), que tiene selector de Mode y no
   tiene motores, tray ni tareas. Para abrir este pill:
   ```sh
   ai-chat-popup --gtk     # desde dotfiles
   criolle-pill            # instalado con el .deb
   ```

3. **Inicio de sesión:** Hyprland no lee `~/.config/autostart` (salvo con uwsm o dex),
   así que el switch *Start at login* no tiene efecto. En `hyprland.conf`:
   ```ini
   exec-once = criolle-pill --collapsed
   ```

4. **Atajo de teclado:**
   ```ini
   bind = SUPER ALT, space, exec, criolle-pill
   ```

5. **Reglas de layer:** el namespace del pill es `ai-chat`.
   ```ini
   layerrule = noanim, ai-chat    # el pill ya anima solo; evita que se crucen animaciones
   # layerrule = blur, ai-chat    # opcional: blur detrás de las zonas transparentes
   ```

6. **Tray:** necesita una barra con soporte StatusNotifierItem, como el módulo `tray` de
   waybar o el tray de Quickshell. Clic izquierdo muestra u oculta; clic derecho abre
   Hide/Show, Restart y Quit.

7. **Notificaciones:** hace falta un daemon (mako, dunst o swaync). Sin él, las tareas de
   fondo terminan igual, pero solo avisa el contador ⧗ del notch.

8. **Selectores de archivo y carpeta:** usan `xdg-desktop-portal-gtk`. Mientras un selector
   está abierto, el pill baja a la capa `BOTTOM` para no taparlo.

## Apariencia: ¿se ve igual que en GNOME?

Los widgets, el CSS, el avatar, los tamaños en em, la sombra y las esquinas son del
propio pill, así que no cambian. Lo que sale del sistema sí puede variar:

| Aspecto | De dónde sale | Si falta |
|---|---|---|
| Color de acento | portal `org.freedesktop.appearance` | azul por defecto de Libadwaita |
| Modo oscuro | portal `color-scheme` | tema claro |
| Fuente y escala de texto | `gtk-font-name`, `text-scaling-factor` | tamaño distinto |
| Nitidez (escala fraccional) | Wayland nativo | — (se ve mejor que en XWayland) |

Para que el acento y el modo oscuro coincidan con GNOME, instala
`xdg-desktop-portal-gtk` y fija los valores con gsettings:

```sh
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
gsettings set org.gnome.desktop.interface accent-color orange
```

## Diferencias de comportamiento conocidas

- **Arrastre en posición libre:** en Wayland mueve los márgenes del layer, no la ventana.
  Se nota igual, pero la posición se guarda relativa al monitor.
- **Colapso al perder el foco:** depende de que el compositor dé y quite el foco de
  teclado a la capa (`KeyboardMode.ON_DEMAND`). Si no colapsa al hacer clic fuera,
  revisa esto primero.
- **Pantalla elegida desconectada:** la lógica de respaldo es la misma; en layer-shell
  `set_monitor` re-ancla la capa.

## Antes de darlo por soportado

Pruebas mínimas en una sesión de Hyprland:

1. abre y colapsa (clic fuera);
2. posiciones top, bottom y free, y arrastrar;
3. elegir otro monitor;
4. selector de archivos por encima del pill;
5. tray: clic izquierdo y clic derecho;
6. notificación de una tarea `/bg`;
7. color de acento y modo oscuro;
8. reiniciar desde el tray.

Lo que falle o haya que ajustar se anota aquí.
