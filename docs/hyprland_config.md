# Criolle Pill on Hyprland: Configuration

Configuration guide for the Criolle Pill floating window on Hyprland, solving transparency issues, borders, and workspace behavior.

---

## Current Configuration in `~/.config/hypr/window.conf`

```ini
layerrule = ignore_alpha 0, match:namespace ai-chat
layerrule = no_anim on, match:namespace ai-chat
workspaceRule = move, match:namespace ai-chat
```

---

## Per line:

### 1. `ignore_alpha 0` (line 6)

**Value:** Integer `0` (was `0.5` float)

**Problem it fixes:** The window became invisible or did not respond to clicks on transparent areas.

**Explanation:** Hyprland expects `ignore_alpha` as integer `0` or `1`, not a float. The `0.5` value caused unpredictable behavior in the blur engine, making the window invisible or preventing clicks on transparent areas.

- `0` = respects the alpha channel (transparent areas are not blurred)
- `1` = completely ignores the alpha channel

### 2. Removed `blur on` (line 6)

**Current configuration:** `layerrule = ignore_alpha 0, match:namespace ai-chat`

**Why:** Hyprland applied its own blur effect to the overlay layer, creating a visible border around the transparent window. By removing it, transparency is handled exclusively by the GTK CSS in `gtk_window.py` (which already has the provider with `STYLE_PROVIDER_PRIORITY_USER + 1` to override theme changes).

### 3. `workspaceRule = move, match:namespace ai-chat` (line 7)

**Why:** In Hyprland, layers by default do not move between workspaces when changing desktops. This rule tells the compositor: **"move the ai-chat window to the current workspace when the user switches"**.

**Effect:**
- ❌ Before: You switched workspaces → the window stayed behind (appearing to "float")
- ✅ After: You switched workspaces → Hyprland automatically moves the window

---

## Integration with Criolle (gtk_window.py)

The `gtk_window.py` file already includes the necessary configuration for GNOME:

- **CSS priority:** `STYLE_PROVIDER_PRIORITY_USER + 1` (line 1548 of gtk_window.py)
- This ensures that `~/.config/gtk-4.0/gtk.css` does not overwrite transparency when the theme changes (Matugen)
- Works together with Hyprland rules to provide consistent transparency in both environments

---

## How to Apply the Changes

```bash
# 1. Reload Hyprland configuration
hyprctl reload

# 2. Restart the application
pkill -f "criolle-pill"
criolle-pill
```

**To verify it works:**

```bash
# Check that the window is on the correct layer
hyprctl layers
# Should show: namespace: ai-chat on layer 3 (overlay)

# Check window properties
hyprctl -j clients | python3 -c "
import json, sys
d = json.load(sys.stdin)
for c in d:
    if 'zen' in c['class'].lower() and 'criolle' in c['title'].lower():
        print('acceptsInput:', c['acceptsInput'])
        print('visible:', c['visible'])
        print('workspace:', c['workspace']['name'])
"
# Should show: acceptsInput: True, visible: True, workspace: 1
```

---

## Change History for this Config

| Line | Change | Effect |
|------|--------|--------|
| 6 | `ignore_alpha 0.5` → `ignore_alpha 0` | Window becomes visible and clickable |
| 6 | Removed `blur on` | No visual border from blur |
| 7 | Added `workspaceRule = move` | Window follows when switching workspaces |

---

## References

- [`window.conf`](/home/zero/dotfiles/hypr/window.conf) — Current configuration in dotfiles
- [`gtk_window.py`](/home/zero/Workspace/personal/criolle/gtk_window.py) — Transparency CSS
- [xwayland.md](/home/zero/dotfiles/docs/hyprland/xwayland.md) — Complementary XWayland rules