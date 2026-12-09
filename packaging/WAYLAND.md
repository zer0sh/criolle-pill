# Criolle Pill on Wayland and Hyprland

Guidelines for using the pill outside of GNOME. **Status:** GNOME (XWayland) is proven.

Hyprland and other layer-shell composers have the code ready, but **not tested**.

## How the mode is chosen

`gtk_window.py` decides at startup:

| Session | `gtk4-layer-shell` | Mode |
|---|---|---|
| Wayland | installed | Native Wayland, overlay with layer-shell |
| Wayland | not installed (e.g. GNOME) | XWayland and Xlib |
| X11 | — | X11 |

To force a mode: `AI_CHAT_BACKEND=wayland` or `AI_CHAT_BACKEND=x11`.

- **GNOME/Mutter** does not implement layer-shell, so in GNOME it always uses XWayland.
- **Hyprland, Sway, niri, river and KDE Plasma 6** do implement it, so with the library installed they use the native mode.

## Hyprland Checklist

1. **Layer-shell:**
   ```sh
   sudo apt install gir1.2-gtk4layershell-1.0
   ```
   Optional (the `.deb` only suggests it, to avoid installing it in GNOME, where it doesn't serve). Without this library the pill falls to XWayland, and
   Hyprland does not respect position well nor "always on top".

2. **Launch with GTK:** with Quickshell running, `scripts/ai-chat-popup` opens the chat
   Old QML (`quickshell/modules/aichat/AiChat.qml`), which has Mode selector and no
   engines, no tray nor tasks. To open this pill:
   ```sh
   ai-chat-popup --gtk     # from dotfiles
   criolle-pill            # installed with the .deb
   ```

3. **Login start:** Hyprland does not read `~/.config/autostart` (except with uwsm or dex),
   so the *Start at login* switch has no effect. In `hyprland.conf`:
   ```ini
   exec-once = criolle-pill --collapsed
   ```

4. **Keyboard shortcut:**
   ```ini
   bind = SUPER ALT, space, exec, criolle-pill
   ```

5. **Layer rules:** the pill's namespace is `ai-chat`.
   ```ini
   layerrule = noanim, ai-chat    # the pill animates by itself; prevents animation overlap
   # layerrule = blur, ai-chat    # optional: blur behind transparent areas
   ```

6. **Tray:** needs a bar with StatusNotifierItem support, like the `tray` module
   of waybar or the Quickshell tray. Left click shows/hide; right click opens
   Hide/Show, Restart and Quit.

7. **Notifications:** a daemon is needed (mako, dunst or swaync). Without it,
   background tasks finish the same way, but only the counter ⧗ of the notch is warned.

8. **File and folder selectors:** use `xdg-desktop-portal-gtk`. While a selector
   is open, the pill goes to the `BOTTOM` layer to not cover it.

## Appearance: Does it look the same as in GNOME?

The widgets, the CSS, the avatar, the sizes in em, the shadow and the corners are from
the pill itself, so they don't change. What comes from the system may vary:

| Aspect | Source | If missing |
|---|---|---|
| Accent color | `org.freedesktop.appearance` portal | default blue from Libadwaita |
| Dark mode | `color-scheme` portal | light theme |
| Text font and scale | `gtk-font-name`, `text-scaling-factor` | different size |
| Fractional scaling sharpness | Native Wayland | — (looks better than XWayland) |

To match the accent and dark mode with GNOME, install
`xdg-desktop-portal-gtk` and fix the values with gsettings:

```sh
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
gsettings set org.gnome.desktop.interface accent-color orange
```

## Known behavioral differences

- **Free position drag:** in Wayland you move the layer margins, not the window.
  It looks the same, but the position is saved relative to the monitor.
- **Collapse on focus loss:** depends on the compositor giving and taking keyboard focus from
  the layer (`KeyboardMode.ON_DEMAND`). If it doesn't collapse when clicking outside,
  check this first.
- **Selected screen disconnected:** the fallback logic is the same; in layer-shell
  `set_monitor` re-anchors the layer.

## Before marking it as supported

Minimum tests in a Hyprland session:

1. open and collapse (click outside);
2. positions top, bottom and free, and dragging;
3. choose another monitor;
4. file selector above the pill;
5. tray: left click and right click;
6. background task notification `/bg`;
7. accent color and dark mode;
8. restart from the tray.

What fails or needs to be noted is recorded here.

---