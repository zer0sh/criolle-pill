"""System tray icon (StatusNotifierItem + com.canonical.dbusmenu) over plain Gio D-Bus.

libayatana-appindicator is GTK3-only and can't live in a GTK4 process, so the
two small D-Bus interfaces it implements are done by hand here. Shown by
GNOME's AppIndicator extension, KDE, waybar's tray, etc.

Left click → `on_activate`; right click → menu built from `items()`.
Nothing polls: the shell calls us, and we signal when the menu changes.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, List, Optional, Tuple

from gi.repository import Gio, GLib

SNI_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
WATCHER = "org.kde.StatusNotifierWatcher"

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewIcon"/>
    <signal name="NewTitle"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
    <signal name="NewToolTip"/>
  </interface>
</node>
"""

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="a(ia{sv})" name="properties" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="name" direction="in"/>
      <arg type="v" name="value" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" name="events" direction="in"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="ai" name="updatesNeeded" direction="out"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})" name="updatedProps"/>
      <arg type="a(ias)" name="removedProps"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
  </interface>
</node>
"""

# (id, label, callback); label "-" is a separator.
MenuItem = Tuple[int, str, Optional[Callable[[], None]]]


class TrayIcon:
    def __init__(
        self,
        app_id: str,
        title: str,
        icon_name: str,
        icon_theme_path: str,
        items: Callable[[], List[MenuItem]],
        on_activate: Callable[[], None],
    ) -> None:
        self.app_id, self.title = app_id, title
        self.icon_name, self.icon_theme_path = icon_name, icon_theme_path
        self._items_fn, self._on_activate = items, on_activate
        self._revision = 1
        self._callbacks: dict = {}
        self._conn: Optional[Gio.DBusConnection] = None
        # Unique per start: Restart re-execs with the same pid, and reusing the old name
        # races with the watcher dropping it when the previous owner vanishes.
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-{time.time_ns() // 1_000_000 % 1_000_000_000}"
        self._owner_id = 0
        self._watch_id = 0
        self._reg_ids: List[int] = []

    # ── lifecycle ────────────────────────────────────────────────────────
    def start(self) -> bool:
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            return False
        sni = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        menu = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self._reg_ids = [
            self._conn.register_object(SNI_PATH, sni, self._sni_call, self._sni_prop, None),
            self._conn.register_object(MENU_PATH, menu, self._menu_call, self._menu_prop, None),
        ]
        self._owner_id = Gio.bus_own_name_on_connection(
            self._conn, self._bus_name, Gio.BusNameOwnerFlags.NONE, None, None
        )
        # (Re-)register whenever a tray host appears — e.g. after a GNOME Shell restart.
        self._watch_id = Gio.bus_watch_name_on_connection(
            self._conn, WATCHER, Gio.BusNameWatcherFlags.NONE, self._on_watcher, None
        )
        return True

    def stop(self) -> None:
        if self._conn is None:
            return
        for reg in self._reg_ids:
            self._conn.unregister_object(reg)
        if self._watch_id:
            Gio.bus_unwatch_name(self._watch_id)
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
        self._reg_ids, self._watch_id, self._owner_id = [], 0, 0

    def _on_watcher(self, conn: Gio.DBusConnection, _name: str, _owner: str) -> None:
        conn.call(
            WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (self._bus_name,)), None, Gio.DBusCallFlags.NONE, -1, None, None,
        )

    def refresh_menu(self) -> None:
        """Labels changed (e.g. Show ↔ Hide): tell the host to fetch the layout again."""
        if self._conn is None:
            return
        self._revision += 1
        self._conn.emit_signal(None, MENU_PATH, "com.canonical.dbusmenu", "LayoutUpdated",
                               GLib.Variant("(ui)", (self._revision, 0)))

    # ── StatusNotifierItem ───────────────────────────────────────────────
    def _sni_prop(self, _conn: Any, _sender: str, _path: str, _iface: str, name: str) -> Optional[GLib.Variant]:
        values = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", self.app_id),
            "Title": GLib.Variant("s", self.title),
            "Status": GLib.Variant("s", "Active"),
            "IconName": GLib.Variant("s", self.icon_name),
            "IconThemePath": GLib.Variant("s", self.icon_theme_path),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", (self.icon_name, [], self.title, "")),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", MENU_PATH),
        }
        return values.get(name)

    def _sni_call(self, _conn: Any, _sender: str, _path: str, _iface: str, method: str,
                  _params: GLib.Variant, invocation: Gio.DBusMethodInvocation) -> None:
        if method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(lambda: self._on_activate() and False)
        invocation.return_value(None)

    # ── dbusmenu ─────────────────────────────────────────────────────────
    def _menu_prop(self, _conn: Any, _sender: str, _path: str, _iface: str, name: str) -> Optional[GLib.Variant]:
        return {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", [self.icon_theme_path]),
        }.get(name)

    @staticmethod
    def _item_props(label: str) -> dict:
        if label == "-":
            return {"type": GLib.Variant("s", "separator")}
        return {"label": GLib.Variant("s", label), "enabled": GLib.Variant("b", True),
                "visible": GLib.Variant("b", True)}

    def _layout(self) -> GLib.Variant:
        items = self._items_fn()
        self._callbacks = {item_id: cb for item_id, _label, cb in items}
        # "av" = array of variants, each a child "(ia{sv}av)" node.
        children = [
            GLib.Variant("(ia{sv}av)", (item_id, self._item_props(label), []))
            for item_id, label, _cb in items
        ]
        root = (0, {"children-display": GLib.Variant("s", "submenu")}, children)
        return GLib.Variant("(u(ia{sv}av))", (self._revision, root))

    def _menu_call(self, _conn: Any, _sender: str, _path: str, _iface: str, method: str,
                   params: GLib.Variant, invocation: Gio.DBusMethodInvocation) -> None:
        if method == "GetLayout":
            invocation.return_value(self._layout())
        elif method == "GetGroupProperties":
            ids = params.unpack()[0]
            labels = {item_id: label for item_id, label, _cb in self._items_fn()}
            props = [(i, self._item_props(labels[i])) for i in ids if i in labels]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (props,)))
        elif method == "GetProperty":
            item_id, name = params.unpack()
            labels = {i: label for i, label, _cb in self._items_fn()}
            value = self._item_props(labels.get(item_id, "")).get(name, GLib.Variant("s", ""))
            invocation.return_value(GLib.Variant("(v)", (value,)))
        elif method == "Event":
            item_id, event_id = params.unpack()[:2]
            self._fire(item_id, event_id)
            invocation.return_value(None)
        elif method == "EventGroup":
            for item_id, event_id, _data, _ts in params.unpack()[0]:
                self._fire(item_id, event_id)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_value(None)

    def _fire(self, item_id: int, event_id: str) -> None:
        callback = self._callbacks.get(item_id)
        if event_id == "clicked" and callback is not None:
            GLib.idle_add(lambda: callback() and False)
