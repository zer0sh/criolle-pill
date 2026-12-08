# Criolle Pill — construir el .deb a mano

Guía para generar e instalar el paquete sin GitHub Actions. El workflow
`.github/workflows/criolle-pill-deb.yml` corre exactamente el mismo script.

## Qué contiene el paquete

| Ruta instalada | Origen |
|---|---|
| `/usr/bin/criolle-pill` | `packaging/criolle-pill` (launcher) |
| `/usr/lib/criolle-pill/*.py`, `connectors/` | código de `ai-agent/chat/` |
| `/usr/lib/criolle-pill/icons/` | íconos propios (escoba, etc.) |
| `/usr/share/applications/zer0sh.criolle.pill.desktop` | `packaging/zer0sh.criolle.pill.desktop` |
| `/usr/share/icons/hicolor/scalable/apps/zer0sh.criolle.pill.svg` | el mismo ícono que usan el tray y las notificaciones |

`Architecture: all`, porque es Python puro. Dependencias: `python3-gi`,
`gir1.2-gtk-4.0`, `gir1.2-adw-1`, `libx11-6` y `libxext6`. Los CLIs de los agentes
(`claude`, `opencode`) **no** vienen en el paquete y se instalan aparte.

Opcional, solo para compositores con layer-shell (Hyprland, Sway, KDE): `gir1.2-gtk4layershell-1.0`
y `libgtk4-layer-shell0`. El paquete solo los sugiere, así que apt no los instala por defecto. En GNOME
no se usan. Ver [WAYLAND.md](WAYLAND.md).

## Requisitos para construir

Solo hacen falta `bash` y `dpkg-deb`, que ya vienen en cualquier Debian/Ubuntu:

```sh
dpkg-deb --version
```

## Construir

```sh
cd ai-agent/chat/packaging
./build-deb.sh               # versión tomada de VERSION
./build-deb.sh 0.2.0         # versión explícita
OUT_DIR=~/debs ./build-deb.sh
```

El script imprime la ruta del paquete generado, por defecto
`packaging/dist/criolle-pill_<versión>_all.deb`. La carpeta `dist/` no se versiona.

Para revisarlo antes de instalar:

```sh
dpkg-deb --info     dist/criolle-pill_0.1.0_all.deb
dpkg-deb --contents dist/criolle-pill_0.1.0_all.deb
```

## Instalar, actualizar y desinstalar

```sh
sudo apt install ./dist/criolle-pill_0.1.0_all.deb   # instala o actualiza, resolviendo dependencias
sudo apt remove criolle-pill
```

La configuración y los datos son del usuario y **no** los toca el paquete:

- `~/.config/criolle-pill/` (`config.json`, `guidelines.md`)
- `~/.cache/criolle-pill/` (log del backend, adjuntos, tareas de fondo)

Tampoco cambian entre la versión de dotfiles y la del .deb.

## Pasar de la versión de dotfiles al .deb

1. Cierra el pill desde el tray (**Quit**).
2. Instala el .deb.
3. Abre **Criolle Pill** desde el menú de aplicaciones o con `criolle-pill`.
4. En ⚙ apaga y vuelve a prender **Start at login**. Así
   `~/.config/autostart/criolle-pill.desktop` se reescribe con `Exec=criolle-pill --collapsed`.
5. Si el atajo de teclado apunta a `scripts/ai-chat-popup`, cámbialo a `criolle-pill`.
6. Opcional: borra `~/.local/share/applications/zer0sh.criolle.pill.desktop`, que es
   la copia local de dotfiles. Si no la borras, tapa la del paquete.

## Tray

El ícono usa StatusNotifierItem, el mismo protocolo que AppIndicator:

- **GNOME:** necesita la extensión *AppIndicator and KStatusNotifierItem Support*
  (`gnome-shell-extension-appindicator`). En Ubuntu ya viene activa.
- **KDE, waybar, etc.:** funciona directo.
- **Clic izquierdo:** muestra u oculta el pill.
- **Clic derecho:** Hide/Show, Restart, Quit.
- Para apagar el tray: `CRIOLLE_PILL_NO_TRAY=1 criolle-pill`.

Para Hyprland, Sway u otros compositores Wayland, ver [WAYLAND.md](WAYLAND.md).

## Publicar una versión (cuando el repo tenga el workflow)

```sh
echo 0.2.0 > ai-agent/chat/packaging/VERSION   # opcional, sirve como referencia
git tag criolle-pill-v0.2.0
git push origin criolle-pill-v0.2.0
```

El tag dispara el workflow: construye el paquete, lo sube como artifact y crea el
release con el `.deb` adjunto. Desde *Run workflow* se puede construir sin publicar
un release.
