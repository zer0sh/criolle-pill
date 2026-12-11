Name:           criolle-pill
Version:        0.2.0
Release:        1%{?dist}
Summary:        Floating chat pill for coding agents (Claude Code, OpenCode, Ollama, Antigravity)
License:        GPL-3.0-or-later
URL:            https://github.com/zer0sh/criolle-pill
Packager:       zer0sh (yopi) <noreply@users.noreply.github.com>
BuildArch:      noarch

Source0:        https://github.com/zer0sh/criolle-pill/archive/refs/tags/criolle-pill-v%{version}.tar.gz

Requires:       python3 >= 3.10
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Recommends:     gtk4-layer-shell

%description
GTK4/Libadwaita floating chat pill for coding agents (Claude Code, OpenCode,
Ollama, Antigravity) with a system tray icon and background tasks.

%prep
%autosetup -n criolle-pill-criolle-pill-v%{version}

%install
install -d %{buildroot}/usr/lib/%{name}/connectors
install -m 0644 *.py %{buildroot}/usr/lib/%{name}/
install -m 0644 connectors/*.py %{buildroot}/usr/lib/%{name}/connectors/
cp -r icons %{buildroot}/usr/lib/%{name}/icons
find %{buildroot}/usr/lib/%{name} -name '__pycache__' -prune -exec rm -rf {} +
find %{buildroot}/usr/lib/%{name} -type d -exec chmod 0755 {} +
find %{buildroot}/usr/lib/%{name} -type f -exec chmod 0644 {} +

install -Dm 0755 packaging/criolle-pill %{buildroot}/usr/bin/%{name}
install -Dm 0644 packaging/zer0sh.criolle.pill.desktop \
  %{buildroot}%{_datadir}/applications/zer0sh.criolle.pill.desktop
install -Dm 0644 icons/hicolor/scalable/apps/zer0sh.criolle.pill.svg \
  %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/zer0sh.criolle.pill.svg
install -Dm 0644 icons/tray/zer0sh.criolle.pill-symbolic.svg \
  %{buildroot}%{_datadir}/icons/hicolor/symbolic/apps/zer0sh.criolle.pill-symbolic.svg

%files
%license LICENSE
%doc readme.md
/usr/bin/%{name}
/usr/lib/%{name}
%{_datadir}/applications/zer0sh.criolle.pill.desktop
%{_datadir}/icons/hicolor/scalable/apps/zer0sh.criolle.pill.svg
%{_datadir}/icons/hicolor/symbolic/apps/zer0sh.criolle.pill-symbolic.svg

%changelog
* Fri Dec 11 2026 zer0sh (yopi) <noreply@users.noreply.github.com> - 0.2.0-1
- Initial RPM spec for Criolle Pill 0.2.0
