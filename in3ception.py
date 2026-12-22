#!/usr/bin/python3 -I
"""Fedora and Ubuntu/X11 nested i3 contexts. Uses only the Python standard library."""
import argparse
import contextlib
import ctypes
import ctypes.util
import fcntl
import html
import json
import os
from pathlib import Path
import pwd
import platform
import re
import secrets
import select
import shlex
import signal
import socket
import stat
import shutil
import subprocess
import sys
import tempfile
import time
import threading
from types import SimpleNamespace

ETC = Path('/etc/in3ception')
HELPER = '/usr/local/libexec/in3ception/session'
RECOVERY = '/usr/local/libexec/in3ception/reset'
COMMAND = '/usr/local/bin/in3'
UBUNTU = platform.freedesktop_os_release().get('ID') == 'ubuntu'
DEFAULT_BACKEND = 'xephyr' if UBUNTU else 'weston'
UBUNTU_AGENT = '/usr/lib/policykit-1-gnome/polkit-gnome-authentication-agent-1'
UBUNTU_PACKAGES = [
    'i3-wm', 'i3status', 'xserver-xephyr', 'xauth', 'x11-utils', 'x11-xserver-utils',
    'x11-xkb-utils', 'dbus-bin', 'dbus-user-session', 'xterm', 'util-linux', 'sudo',
    'openssh-client', 'git', 'rofi', 'pkexec',
    'feh', 'xdotool', 'acl', 'xclip', 'systemd', 'libpam-systemd', 'fonts-dejavu-core',
]
PACKAGES = ['i3', 'i3status', 'xorg-x11-server-Xephyr', 'xorg-x11-xauth',
            '/usr/bin/xdpyinfo', '/usr/bin/xprop', 'dbus-daemon', 'xterm', 'util-linux',
            'openssh-clients', 'git', 'rofi', 'polkit',
            'feh', '/usr/bin/xrdb', '/usr/bin/setxkbmap', '/usr/bin/xrandr', 'xdotool', 'acl', 'xclip',
            'weston', 'xorg-x11-server-Xwayland', 'glx-utils', 'vulkan-tools',
            'gcc', 'pkgconf-pkg-config', 'weston-devel', 'libxcb-devel']
POLICY = Path('/usr/share/polkit-1/actions/org.in3ception.policy')
RESOURCES = Path('/usr/local/share/in3ception')
CUSTOMIZATIONS = {
    'redshift': 'Start Redshift at login (5000 K day, 4000 K night)',
    'kitty': 'Create personal Kitty defaults only if ~/.config/kitty/kitty.conf is absent',
    'status': 'Create a battery and clock i3status config only if no personal config exists',
    'alt': 'Change the host $mod to Alt (Mod1)',
    'polkit': 'Start a Polkit authentication agent at login',
    'lock': 'Start xss-lock with i3lock',
    'numlock': 'Enable Num Lock at login',
    'keyboard': 'Use the US international keyboard layout',
    'dpi': 'Merge the bundled 120 DPI X resources',
    'dark': 'Set persistent GTK dark theme preferences',
    'font': 'Set the persistent GTK interface font to Adwaita Sans 11',
    'flameshot': 'Add Print shortcuts and enable X11 capture for the host',
    'brightness': 'Bind the screen brightness keys',
    'volume': 'Bind the volume keys',
    'media': 'Bind Alt+PageUp, PageDown and Pause to playerctl',
    'power': 'Bind Alt+Ctrl+F1–F3 to system power profiles',
    'asus': 'Bind Alt+F6–F9 to ASUS cooling profiles (requires asusctl)',
    'network': 'Start the NetworkManager tray applet',
    'bluetooth': 'Start the Blueman tray applet',
    'autostart': 'Start XDG autostart applications with dex',
}
PERSONAL_DEFAULTS = {
    'kitty': ('.config/kitty/kitty.conf', 'desktop/kitty.conf'),
    'status': ('.config/i3status/config', 'desktop/host/.config/i3status/config'),
}
ASSET_GROUPS = {
    'xresources': '.Xresources', 'status': '.config/i3status/config',
    'kitty': '.config/kitty/kitty.conf', 'scripts': '.config/i3/*.sh',
    'rofi': '.config/rofi/**/*.rasi',
}
SESSION_MODE = 'in3-session'
HARDWARE = re.compile(r'(XF86|\$asus_profile|\$power_profile|\$mode_redshift|'
                      r'\$mode_shutdown|\$kill_redshift|\basusctl\b|\bsupergfxctl\b|'
                      r'\bpactl\b|\bplayerctl\b|\bopenvpn3\b|\bredshift\b|'
                      r'\bbrightnessctl\b|\bsystemctl\s+(suspend|reboot|poweroff)|\bi3lock\b)')
# Advertised rate for hidden GPU contexts. Rendering is suspended separately;
# 10 Hz is a fallback for older modules.
HIDDEN_REFRESH_MHZ = 10000
FIELD_HELP = {
     'refresh': 'GPU mode: auto follows the monitor when you move the workspace or reconnect a display. You can also set 10–600 Hz up to the host refresh rate.',
     'backend': 'Ubuntu uses Xephyr. Fedora also supports Weston + Xwayland for accelerated OpenGL and Vulkan. Stop the session before switching.',
     'gpu': 'Auto uses the system default. NVIDIA enables PRIME offload with an existing NVIDIA driver. All contexts share the physical GPU.',
     'id': 'A context groups work under a separate Linux user. Choose an ID such as personal or client-a. Use lowercase letters, digits, underscores or hyphens.',
     'name': 'Label shown in menus and the session window. Changing it leaves the ID and Linux username intact.',
     'user': 'Linux account with its own home and credentials, e.g. ctx-personal. Save creates it unless you select Use existing account.',
     'geometry': 'Auto fills the monitor. You can specify an initial size such as 1920x1080. The inner display follows the window size.',
     'color': 'Focused window border color in hex, e.g. #285577. Select Rebuild i3 to apply changes to an existing desktop.',
     'wallpaper': 'Absolute host path to a PNG, JPEG, WebP, GIF or BMP. The image is copied to the context and scaled to fill the screen. Leave blank for black.',
      'key': 'Ctrl+Super+digit opens this context. 1 is reserved for HOST. Alt+digit changes workspaces. Without a shortcut, use Ctrl+Super+Space.',
     'browser': 'Installed browser to launch with this user profile, or none. Select Rebuild i3 to apply changes to an existing desktop.',
     'autostart': 'Start in the background when you log in to i3. Open windows do not survive a reboot.',
     'linger': 'Start systemd user services such as rootless Docker at boot and keep them after logout. Applies to the entire account. Off by default.',
     'clipboard': 'Share copied text and PNG images with the host and other participating contexts. Disable this to keep new copies private.',
     'display': 'Unique internal X server number, e.g. 101 for :101. The suggested number is available.',
     'workspace': 'Host i3 workspace for this desktop, e.g. 90: PERSONAL. Use Alt inside the session for workspaces 1–10.',
     'git_name': 'Author name recorded in Git commits. Leave blank to keep the current setting.',
     'git_email': 'Email recorded in Git commits. Use a noreply address for privacy. Leave blank to keep the current setting.',
     'reset_i3': 'Rebuild i3 and utilities from the imported template. This applies the color and browser settings and replaces local changes. The previous i3 config is backed up.',
     'use_existing_user': 'Use an existing Linux account. Its home permissions will change to 0700 and missing folders will be created. Leave off for new users.',
     'password': 'Optional Linux login password for this user. Enter it twice. The menu works without a password for this account.',
}


class Cancelled(Exception):
    """A graphical dialog was dismissed without applying changes."""


def fail(message):
    raise ValueError(message)


def run(args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def identifier(value):
    if not re.fullmatch(r'[a-z][a-z0-9_-]{0,30}', value):
        fail('Invalid ID: use up to 31 lowercase letters, digits, underscores or hyphens.')
    return value


def parse_refresh(value):
    if str(value).strip().lower() == 'auto':
        return 'auto'
    try:
        result = int(str(value).strip())
    except ValueError:
        fail('Invalid refresh rate: use auto or an integer from 10 to 600 Hz.')
    if not 10 <= result <= 600:
        fail('Invalid refresh rate: use auto or an integer from 10 to 600 Hz.')
    return result


def validate(context):
    if not isinstance(context, dict):
        fail('Invalid context.')
    for field in ('id', 'user', 'name', 'geometry', 'color', 'key', 'browser'):
        if not isinstance(context.get(field), str):
            fail('Invalid context field: ' + field)
    if type(context.get('autostart')) is not bool:
        fail('autostart must be a boolean.')
    if 'clipboard' in context and type(context['clipboard']) is not bool:
        fail('clipboard must be a boolean.')
    if 'linger' in context and type(context['linger']) is not bool:
        fail('linger must be a boolean.')
    wallpaper = context.get('wallpaper', '')
    if (not isinstance(wallpaper, str) or len(wallpaper) > 4096 or
            any(c in wallpaper for c in '\n\r\x00') or (wallpaper and not Path(wallpaper).is_absolute())):
        fail('Use an absolute wallpaper path or leave it blank.')
    if context.get('backend', 'xephyr') not in ('xephyr', 'weston'):
        fail('Invalid graphics backend: use xephyr or weston.')
    if context.get('gpu', 'auto') not in ('auto', 'nvidia'):
        fail('Invalid GPU: use auto or nvidia.')
    if context.get('gpu', 'auto') == 'nvidia' and context.get('backend', 'xephyr') != 'weston':
        fail('NVIDIA requires the weston backend.')
    refresh = context.get('refresh', 'auto')
    if refresh != 'auto' and (type(refresh) is not int or not 10 <= refresh <= 600):
        fail('Invalid refresh rate: use auto or an integer from 10 to 600 Hz.')
    for field in ('git_name', 'git_email'):
        if field in context and (not isinstance(context[field], str) or
                                 len(context[field]) > 512 or
                                 any(c in context[field] for c in '\n\r\x00')):
            fail('Invalid Git identity: ' + field)
    identifier(context['id'])
    identifier(context['user'])
    for field, low, high in [('display', 100, 59999), ('workspace', 1, 9999)]:
        if type(context[field]) is not int or not low <= context[field] <= high:
            fail(f'{field}: must be between {low} and {high}.')
    if context['geometry'] != 'auto' and not re.fullmatch(r'[1-9][0-9]{1,4}x[1-9][0-9]{1,4}', context['geometry']):
        fail('Invalid resolution: use auto or a size such as 1920x1080.')
    if (context.get('backend') == 'weston' and context['geometry'] != 'auto'
            and any(int(size) > 8192 for size in context['geometry'].split('x'))):
        fail('Weston accepts up to 8192 pixels per dimension at startup.')
    if not re.fullmatch(r'#[0-9a-fA-F]{6}', context['color']):
        fail('Invalid color. Example: #285577.')
    if context['key'] and not re.fullmatch(r'[0-9]', context['key']):
        fail('Ctrl+Super shortcut must be a digit or blank.')
    if 'key_configured' in context and type(context['key_configured']) is not bool:
        fail('key_configured must be a boolean.')
    if not re.fullmatch(r'[\w .-]{1,60}', context['name']):
        fail('Invalid display name: use letters, digits, spaces, periods or hyphens.')
    if context['browser'] not in ('none', 'firefox', 'chromium', 'google-chrome-stable'):
        fail('Invalid browser.')
    return context


def contexts(uid):
    directory = ETC / str(uid) / 'contexts'
    return [validate(json.loads(p.read_text())) for p in sorted(directory.glob('*.json'))]


def context_for(uid, name):
    identifier(name)
    for ctx in contexts(uid):
        if ctx['id'] == name:
            return ctx
    fail(f'Unknown context: {name}.')


def write(path, text, mode=0o644, owner=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.new')
    # Do not follow a preexisting temporary symlink, including in a user's home.
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, 'w') as output:
            output.write(text)
        temporary.chmod(mode)
        if owner:
            os.chown(temporary, owner.pw_uid, owner.pw_gid)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def root_host(args):
    if os.geteuid() != 0:
        fail('This command requires sudo.')
    name = args.host_user or os.environ.get('SUDO_USER')
    if not name:
        fail('Specify --host-user USER when running directly as root.')
    host = pwd.getpwnam(name)
    identifier(host.pw_name)
    if host.pw_uid == 0:
        fail('The host user cannot be root.')
    return host


def current_i3(home):
    modern = Path(home) / '.config/i3/config'
    return modern if modern.exists() else Path(home) / '.i3/config'


def desktop_arguments(parser):
    parser.add_argument('--configure-i3', action=argparse.BooleanOptionalAction,
                        help='Append only the in3 navigation include to host i3 (default: leave unchanged)')
    parser.add_argument('--template', choices=('minimal', 'bundled', 'host'),
                        help='Template for new or explicitly rebuilt contexts (initially minimal)')
    parser.add_argument('--import-assets', help='With --template host: ' + ','.join(ASSET_GROUPS))
    parser.add_argument('--customize', help='Opt-in host settings: ' + ','.join(CUSTOMIZATIONS) + ',none')


def selection(value, allowed):
    if not value or value == 'none':
        return set()
    chosen = {item.strip() for item in value.split(',')}
    invalid = chosen - set(allowed)
    if invalid:
        fail('Unknown desktop option: ' + ', '.join(sorted(invalid)))
    return chosen


def minimal_template():
    # Keep the host modifier and the nested desktop's bindings independent.
    lines = ['set $mod Mod1', 'font pango:monospace 10', 'floating_modifier $mod',
             'bindsym $mod+Return exec xterm', 'bindsym $mod+d exec rofi -show drun',
             'bindsym $mod+Shift+q kill', 'bindsym $mod+f fullscreen toggle',
             'bindsym $mod+Shift+space floating toggle', 'bindsym $mod+space focus mode_toggle',
             'bindsym $mod+h split h', 'bindsym $mod+v split v']
    for direction in ('left', 'right', 'up', 'down'):
        lines.extend([f'bindsym $mod+{direction} focus {direction}',
                      f'bindsym $mod+Shift+{direction} move {direction}'])
    for number in range(1, 11):
        lines.extend([f'bindsym $mod+{number % 10} workspace number {number}',
                      f'bindsym $mod+Shift+{number % 10} move container to workspace number {number}'])
    return dict(source='minimal', config='\n'.join(lines) + '\n', assets={})


def install_host_defaults(args):
    """Seed a fresh host as its user; never overwrite existing dotfiles."""
    if os.geteuid() == 0:
        fail('Install host dotfiles as the host user, without root privileges.')
    payload = json.loads(sys.stdin.read())
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if current_i3(home).exists():
        return
    for relative in payload['assets']:
        if not asset_allowed(relative):
            fail('Desktop file not allowed: ' + relative)
    for relative, text in payload['assets'].items():
        path = home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open('x') as output:
                output.write(text)
        except FileExistsError:
            continue
        path.chmod(0o700 if relative.endswith('.sh') else 0o600)
    config = home / '.config/i3/config'
    config.parent.mkdir(parents=True, exist_ok=True)
    # Validate before creating the actual config; run only as the host user.
    with tempfile.NamedTemporaryFile(mode='w', dir=config.parent, suffix='.candidate') as candidate:
        candidate.write(payload['config'])
        candidate.flush()
        validate_i3_config(candidate.name)
    with config.open('x') as output:
        output.write(payload['config'])
    config.chmod(0o600)


def ensure_host_defaults(host, source):
    if current_i3(host.pw_dir).exists():
        return
    defaults = source.parent / 'desktop/host'
    config = defaults / '.config/i3/config'
    if not config.is_file():
        fail('Missing default file desktop/host/.config/i3/config.')
    assets = {str(path.relative_to(defaults)): path.read_text()
              for path in defaults.rglob('*')
              if path.is_file() and asset_allowed(str(path.relative_to(defaults)))}
    screenshot = source.parent / 'desktop/flameshot-window.sh'
    if screenshot.exists():
        assets.setdefault('.config/i3/flameshot-window.sh', screenshot.read_text())
    text = config.read_text()
    if UBUNTU:
        text = text.replace('/usr/libexec/xfce-polkit', UBUNTU_AGENT)
    run(['runuser', '-u', host.pw_name, '--', '/usr/bin/python3', '-I', COMMAND, '_host-defaults'],
        input=json.dumps(dict(config=text, assets=assets)), text=True, cwd=host.pw_dir)


def asset_allowed(relative):
    return (relative in ('.Xresources', '.config/i3status/config', '.config/kitty/kitty.conf') or
            bool(re.fullmatch(r'\.config/i3/[a-zA-Z0-9_.-]+\.sh', relative)) or
            bool(re.fullmatch(r'\.config/rofi/[a-zA-Z0-9_./-]+\.rasi', relative)) and
            '..' not in Path(relative).parts)


def snapshot(args):
    """Read reusable desktop settings as the host, not as root."""
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    config = current_i3(home)
    if not config.is_file():
        fail('No current i3 configuration to import.')
    groups = selection(args.import_assets, ASSET_GROUPS)
    assets = {}
    for group in groups:
        for path in home.glob(ASSET_GROUPS[group]):
            relative = str(path.relative_to(home))
            if asset_allowed(relative) and path.is_file() and path.resolve() == path:
                assets[relative] = path.read_text()
    print(json.dumps(dict(config=without_extras(config.read_text()), source=str(config),
                          home=str(home), assets=assets)))


def import_current_i3(host, groups=()):
    result = run(['runuser', '-u', host.pw_name, '--', '/usr/bin/python3', '-I',
                  COMMAND, '_snapshot', '--import-assets', ','.join(sorted(groups))],
                 cwd=host.pw_dir, capture_output=True, text=True)
    data = json.loads(result.stdout)
    write(ETC / str(host.pw_uid) / 'template.json', json.dumps(data, indent=2) + '\n', 0o600)
    print(f'Imported template from {data["source"]} ({len(data["assets"])} utility files).')


def set_template(host, source, choice, groups):
    path = ETC / str(host.pw_uid) / 'template.json'
    if choice is None and path.exists():
        return
    if choice == 'host':
        import_current_i3(host, groups)
        return
    data = minimal_template()
    if choice == 'bundled':
        defaults = source.parent / 'desktop/host'
        text = (defaults / '.config/i3/config').read_text()
        # The optional layout does not change GTK, keyboard or Num Lock settings.
        text = '\n'.join(line for line in text.splitlines()
                         if 'desktop-settings.sh' not in line and 'Num_Lock' not in line)
        assets = {'.config/i3status/config': (defaults / '.config/i3status/config').read_text(),
                  '.config/i3/flameshot-window.sh': (source.parent / 'desktop/flameshot-window.sh').read_text()}
        data = dict(source='bundled', config=text, assets=assets)
    write(path, json.dumps(data, indent=2) + '\n', 0o600)


def install_assets(args):
    """This runs as the destination user so home symlinks cannot gain root writes."""
    payload = json.loads(sys.stdin.read())
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    for relative, text in payload['assets'].items():
        if not asset_allowed(relative):
            fail('Desktop file not allowed: ' + relative)
        path = home / relative
        if payload['overwrite']:
            write(path, text, 0o700 if relative.endswith('.sh') else 0o600)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                             0o700 if relative.endswith('.sh') else 0o600)
            except FileExistsError:
                print(f'Keeping existing {relative}')
                continue
            with os.fdopen(fd, 'w') as output:
                output.write(text)


def logical_lines(text):
    pending = ''
    for line in text.splitlines():
        pending += line
        if line.rstrip().endswith('\\'):
            pending = pending.rstrip()[:-1] + ' '
        else:
            yield pending
            pending = ''
    if pending:
        yield pending


def adapted_inner_config(ctx, template):
    """Reuse the desktop, while machine-level actions stay in the host i3."""
    result = [f'# in3g: {ctx["name"]}']
    skipped_mode = False
    for line in logical_lines(template['config']):
        stripped = line.strip()
        if skipped_mode:
            if stripped == '}':
                skipped_mode = False
            continue
        if stripped.startswith('mode ') and HARDWARE.search(stripped):
            skipped_mode = True
            continue
        if stripped.startswith('#'):
            result.append(line)
            continue
        if stripped.startswith(('bindsym ', 'bindcode ', 'set ')) and HARDWARE.search(stripped):
            continue
        if stripped.startswith('include ') and 'in3ception' in stripped:
            continue
        if stripped.startswith(('exec ', 'exec_always ')):
            # Startup of hardware services, applets and screen locking is host-only.
            if 'desktop-settings.sh' not in line and 'xdotool key Num_Lock' not in line:
                continue
        if re.match(r'set\s+\$mod\s+', stripped):
            line = 'set $mod Mod1'
        # Capture shortcuts belong to the focused desktop, not the host.
        if template.get('home'):
            line = line.replace(template['home'], '~')
        result.append(line)
    if not any(re.match(r'^set\s+\$mod\s+', line) for line in result):
        fail('The current configuration must define set $mod.')
    color = ctx['color']
    result += [f'client.focused {color} {color} #ffffff {color} {color}']
    if ctx['browser'] != 'none':
        result += [f'exec --no-startup-id {ctx["browser"]}']
    return '\n'.join(result) + '\n'


def validate_i3_config(path):
    """i3 -C initializes runtime paths even though it never opens a display."""
    user = pwd.getpwuid(os.geteuid())
    with tempfile.TemporaryDirectory(prefix='in3-i3-check-', dir='/tmp') as directory:
        env = dict(PATH='/usr/local/bin:/usr/bin:/bin', HOME=user.pw_dir,
                   USER=user.pw_name, LOGNAME=user.pw_name, LANG='C.UTF-8',
                   XDG_RUNTIME_DIR=directory)
        result = subprocess.run(['i3', '-C', '-c', str(path)], env=env,
                                capture_output=True, text=True)
        if result.returncode:
            fail('Invalid i3 config:\n' + (result.stderr + result.stdout).strip())


def apply_host_config(args):
    config = Path(args.config)
    candidate = config.with_name(config.name + '.in3-candidate')
    original = config.read_text()
    data = sys.stdin.read()
    if getattr(args, 'options', False):
        options = json.loads(data)
        data = prepare_host_config(original, os.getuid(), **options)
        if data == original:
            return
    fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w') as output:
            output.write(data)
        validate_i3_config(candidate)
        if config.read_text() != original:
            fail('i3 config changed during installation. Retry after saving your edits.')
        with os.fdopen(os.open(args.backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as backup:
            backup.write(original)
        config.write_text(data)
        print(f'Updated {config}. Backup: {args.backup}')
    finally:
        candidate.unlink(missing_ok=True)


def configure_inner(host, target, ctx, overwrite=False):
    template_file = ETC / str(host.pw_uid) / 'template.json'
    if not template_file.exists():
        fail('Missing context template. Run the in3g installer again.')
    template = json.loads(template_file.read_text())
    config = ETC / str(host.pw_uid) / 'i3' / f'{ctx["id"]}.conf'
    if config.exists() and not overwrite:
        return
    candidate = config.with_name(config.name + '.candidate')
    write(candidate, adapted_inner_config(ctx, template))
    try:
        run(['runuser', '-u', host.pw_name, '--', '/usr/bin/python3', '-I',
             COMMAND, '_check-i3', candidate], cwd=host.pw_dir)
        # Snapshot includes only explicitly supported, reusable desktop configuration.
        run(['runuser', '-u', target.pw_name, '--', '/usr/bin/python3', '-I',
             COMMAND, '_assets'], input=json.dumps(dict(assets=template['assets'], overwrite=overwrite)),
            text=True, cwd=target.pw_dir)
        if config.exists():
            write(config.with_name(config.name + '.backup-' + str(time.time_ns())), config.read_text())
        write(config, candidate.read_text())
    finally:
        candidate.unlink(missing_ok=True)


def workspace_label(ctx):
    return f'{ctx["workspace"]}: {ctx["name"]}'


def quoted(value):
    return json.dumps(value, ensure_ascii=False)


def window_criteria(ctx):
    window_class = 'In3GPU' if ctx.get('backend') == 'weston' else 'Xephyr'
    return f'[class="^{window_class}$" instance="^in3-{ctx["id"]}$"]'


def nested_window(properties):
    return properties.get('class') in ('Xephyr', 'In3GPU')


def gpu_environment(ctx):
    if ctx.get('backend') == 'weston' and ctx.get('gpu') == 'nvidia':
        return {'__NV_PRIME_RENDER_OFFLOAD': '1', '__GLX_VENDOR_LIBRARY_NAME': 'nvidia',
                '__VK_LAYER_NV_optimus': 'NVIDIA_only'}
    # Empty overrides restore automatic selection, including activation
    # environments left by a previous NVIDIA session of the same Unix user.
    return {'__NV_PRIME_RENDER_OFFLOAD': '', '__GLX_VENDOR_LIBRARY_NAME': '',
            '__VK_LAYER_NV_optimus': ''}


def host_hardware_bindings(text):
    inside_mode = False
    for line in logical_lines(text):
        stripped = line.strip()
        if stripped.startswith('mode '):
            inside_mode = True
        if inside_mode:
            if stripped == '}':
                inside_mode = False
            continue
        if stripped.startswith(('bindsym ', 'bindcode ')) and HARDWARE.search(line) and 'flameshot' not in line:
            yield stripped


def navigation_bindings(uid):
    lines = ['bindsym Mod4+Escape exec --no-startup-id in3 host',
             'bindsym Mod4+Control+1 exec --no-startup-id in3 host',
             'bindsym Mod4+Tab exec --no-startup-id in3 switch --held',
             'bindsym Mod4+Shift+Tab exec --no-startup-id in3 switch --held --reverse',
             'bindsym --release Mod4+Control+space exec --no-startup-id in3 menu']
    for ctx in contexts(uid):
        if ctx['key'] and ctx['key'] != '1':
            lines += [f'bindsym Mod4+Control+{ctx["key"]} exec --no-startup-id in3 start {ctx["id"]}']
    return lines


def remap_power_shortcuts(text):
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith('bindsym ') and ('$power_profile' in line or 'powerprofilesctl' in line):
            line = re.sub(r'((?:\$mod|Mod4)\+(?:Control|Ctrl)\+)([123])(?=\s)', r'\1F\2', line)
        lines.append(line)
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def restore_workspace_bindings(text):
    # Restore only lines commented by our previous navigation implementation.
    return re.sub(r'(?m)^# in3 navigation replaces: ([^\n]*)$', r'\1', text)


def host_workspace_bindings(text):
    inside_mode = False
    for line in logical_lines(restore_workspace_bindings(text)):
        stripped = line.strip()
        if stripped.startswith('mode '):
            inside_mode = True
        if inside_mode:
            if stripped == '}':
                inside_mode = False
            continue
        if re.match(r'bindsym\s+(?:--\S+\s+)*(?:\$mod|Mod4)\+[0-9]\s+workspace\b', stripped):
            yield stripped


def host_config(uid):
    lines = ['# Generated by in3; Super: session navigation.', *navigation_bindings(uid),
             'exec_always --no-startup-id in3 watch',
             'no_focus [class="^Xephyr$" instance="^in3-.*$"]',
              'for_window [class="^Xephyr$" instance="^in3-.*$"] border pixel 0, fullscreen enable']
    lines += ['no_focus [class="^In3GPU$" instance="^in3-.*$"]',
              'for_window [class="^In3GPU$" instance="^in3-.*$"] border pixel 0, fullscreen enable']
    for ctx in contexts(uid):
        lines += [f'assign {window_criteria(ctx)} → {quoted(workspace_label(ctx))}']
        if ctx['autostart']:
            lines += [f'exec --no-startup-id in3 start {ctx["id"]} --background']
    template = ETC / str(uid) / 'template.json'
    data = json.loads(template.read_text()) if template.exists() else {}
    source = '' if data.get('source') in ('minimal', 'bundled') else remap_power_shortcuts(data.get('config', ''))
    lines += [f'mode "{SESSION_MODE}" {{',
              *['    ' + line for line in navigation_bindings(uid)],
               *['    ' + line for line in host_hardware_bindings(source)], '}']
    return '\n'.join(lines) + '\n'


EXTRAS_BEGIN = '# BEGIN in3 optional desktop settings'
EXTRAS_END = '# END in3 optional desktop settings'


def without_extras(text):
    if EXTRAS_BEGIN not in text and EXTRAS_END not in text:
        return text
    if text.count(EXTRAS_BEGIN) != 1 or text.count(EXTRAS_END) != 1:
        fail('Unexpected in3 markings in i3 config. Review the optional settings block.')
    cleaned, count = re.subn(rf'(?ms)^{EXTRAS_BEGIN}\n.*?^{EXTRAS_END}\n?', '', text)
    if not count:
        fail('Invalid optional settings block in i3 config.')
    return cleaned


def extra_lines(choices):
    startup = {
        'redshift': 'redshift -P -t 5000:4000',
        'polkit': UBUNTU_AGENT if UBUNTU else '/usr/libexec/xfce-polkit',
        'lock': 'xss-lock --transfer-sleep-lock -- i3lock --nofork',
        'numlock': 'numlockx on',
        'keyboard': 'setxkbmap -layout us -variant intl',
        'dpi': f'xrdb -merge {RESOURCES}/Xresources',
        'dark': 'gsettings set org.gnome.desktop.interface color-scheme prefer-dark',
        'font': "gsettings set org.gnome.desktop.interface font-name 'Adwaita Sans 11'",
        'network': 'nm-applet', 'bluetooth': 'blueman-tray',
        'autostart': 'dex --autostart --environment i3' if UBUNTU else 'dex-autostart --autostart --environment i3',
    }
    for key, command in startup.items():
        if key in choices:
            yield 'exec --no-startup-id ' + command
    if 'flameshot' in choices:
        yield 'bindsym --release Control+Print exec --no-startup-id flameshot full --clipboard'
        yield 'bindsym --release Control+Shift+Print exec --no-startup-id flameshot gui --clipboard'
        yield f'bindsym --release Control+Mod1+Print exec --no-startup-id bash {RESOURCES}/flameshot-window.sh'
    if 'brightness' in choices:
        for key, step in [('Up', '0.05'), ('Down', '-0.05')]:
            yield f'bindsym XF86MonBrightness{key} exec --no-startup-id bash {RESOURCES}/adjust-brightness.sh {step}'
    if 'volume' in choices:
        for key, action in [('RaiseVolume', 'volume @DEFAULT_SINK@ +5%'), ('LowerVolume', 'volume @DEFAULT_SINK@ -5%'),
                            ('Mute', 'mute @DEFAULT_SINK@ toggle')]:
            yield f'bindsym XF86Audio{key} exec --no-startup-id pactl set-sink-{action}'
    if 'media' in choices:
        for key, action in [('Prior', 'previous'), ('Next', 'next'), ('Pause', 'play-pause')]:
            yield f'bindsym Mod1+{key} exec --no-startup-id playerctl {action}'
    if 'power' in choices:
        for number, profile in enumerate(('power-saver', 'balanced', 'performance'), 1):
            yield f'bindsym Mod1+Control+F{number} exec --no-startup-id bash {RESOURCES}/power-profile.sh {profile}'
    if 'asus' in choices:
        for number, profile in enumerate(('next', 'quiet', 'balanced', 'performance'), 6):
            yield f'bindsym Mod1+F{number} exec --no-startup-id bash {RESOURCES}/asus-profile.sh {profile}'


def prepare_host_config(text, uid, navigation=True, extras=None):
    changed = text
    include = f'include /etc/in3ception/{uid}/host.conf'
    if navigation and include not in map(str.strip, changed.splitlines()):
        changed += ('' if changed.endswith('\n') else '\n') + include + '\n'
    if extras is not None:
        if 'alt' in extras:
            changed, count = re.subn(r'(?m)^[ \t]*set[ \t]+\$mod[ \t]+\S+[ \t]*$',
                                     'set $mod Mod1', changed)
            if not count:
                fail('Missing set $mod in host i3 config. Cannot select Alt.')
        if set(extras) - PERSONAL_DEFAULTS.keys() - {'alt'} or not extras:
            changed = without_extras(changed)
            lines = list(extra_lines(extras))
            if lines:
                if not changed.endswith('\n'):
                    changed += '\n'
                changed += '\n'.join([EXTRAS_BEGIN, *lines, EXTRAS_END, ''])
    return changed


def integrate_i3(host, navigation=True, extras=None):
    config = current_i3(host.pw_dir)
    if not config.exists():
        fail('Missing host i3 config. Start an i3 session first.')
    backup = config.with_name('config.in3-backup-' + str(time.time_ns()))
    # Work as host when writing/validating inside a user-controlled directory.
    run(['runuser', '-u', host.pw_name, '--', '/usr/bin/python3', '-I',
         COMMAND, '_apply-host', config, backup, '--options'],
        input=json.dumps(dict(navigation=navigation, extras=extras)), text=True, cwd=host.pw_dir)


def next_context_key(existing):
    used = {ctx['key'] for ctx in existing if ctx['key']}
    return next((key for key in '234567890' if key not in used), '')


def migrate_context_keys(host):
    registered = sorted(contexts(host.pw_uid), key=lambda ctx: (ctx['workspace'], ctx['id']))
    # Old installations assigned 1 to the first context. Shift that layout once;
    # the absence of key 1 makes subsequent installations idempotent.
    if any(ctx['key'] == '1' for ctx in registered):
        shifted = dict(zip('123456789', '234567890'))
        for ctx in registered:
            if ctx['key']:
                ctx['key'] = shifted.get(ctx['key'], '')
    kept = []
    pending = []
    for ctx in registered:
        if ctx['key'] and ctx['key'] not in {c['key'] for c in kept}:
            kept.append(ctx)
        elif not ctx['key'] and ctx.get('key_configured'):
            kept.append(ctx)  # Explicitly choosing no shortcut survives reinstall.
        else:
            pending.append(ctx)
    for ctx in pending:
        key = next_context_key(kept)
        ctx['key'] = key
        kept.append(ctx)
    for ctx in kept:
        ctx['key_configured'] = True
        write(ETC / str(host.pw_uid) / 'contexts' / f'{ctx["id"]}.json', json.dumps(ctx, indent=2) + '\n')


def migrate_inner_modifiers(host):
    for ctx in contexts(host.pw_uid):
        config = ETC / str(host.pw_uid) / 'i3' / f'{ctx["id"]}.conf'
        if not config.exists():
            continue
        original = config.read_text()
        changed, count = re.subn(r'(?m)^[ \t]*set[ \t]+\$mod[ \t]+\S+[ \t]*$',
                                 'set $mod Mod1', original)
        changed = restore_capture_bindings(changed)
        if not count or changed == original:
            continue
        candidate = config.with_name(config.name + '.modifiers-candidate')
        write(candidate, changed)
        try:
            run(['runuser', '-u', host.pw_name, '--', '/usr/bin/python3', '-I',
                 COMMAND, '_check-i3', candidate], cwd=host.pw_dir)
            write(config.with_name(config.name + '.backup-' + str(time.time_ns())), original)
            write(config, changed)
        finally:
            candidate.unlink(missing_ok=True)
        if service_active(host.pw_uid, ctx['id']):
            target = pwd.getpwnam(ctx['user'])
            directory = Path('/run/in3ception') / str(host.pw_uid) / ctx['id']
            result = run(['runuser', '-u', target.pw_name, '--', 'env', '-i',
                          'PATH=/usr/local/bin:/usr/bin:/bin', f'HOME={target.pw_dir}',
                          f'DISPLAY=:{ctx["display"]}', f'XAUTHORITY={directory / "Xauthority"}',
                          f'XDG_RUNTIME_DIR={directory}', 'LANG=C.UTF-8', 'i3-msg', 'reload'],
                         cwd=target.pw_dir, capture_output=True, text=True)
            if not all(item.get('success') for item in json.loads(result.stdout)):
                fail(f'Could not reload i3 for {ctx["id"]}: {result.stdout}')
        print(f'{ctx["id"]}: updated shortcuts while preserving settings and applications.')


def restore_capture_bindings(text):
    # Undo only our legacy remapping, on Flameshot binding lines.
    lines = []
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith(('bindsym ', 'bindcode ')) and 'flameshot' in line:
            line = re.sub(r'(?<![\w+])\$mod\+Shift\+Print\b', 'Ctrl+Shift+Print', line)
            line = re.sub(r'(?<![\w+])\$mod\+Print\b', 'Ctrl+Print', line)
        lines.append(line)
    return ''.join(lines)


def watch_process_argv(arguments):
    if len(arguments) < 3 or arguments[-2:] != [COMMAND, 'watch']:
        return False
    return (re.fullmatch(r'python3(?:\.\d+)?', Path(arguments[0]).name) is not None and
            all(argument in ('-I', '-B', '-u') for argument in arguments[1:-2]))


def stop_installed_watchers(host):
    # exec_always starts the observer again on reload. Release its lock so the
    # next observer uses the updated code instead of silently keeping the old one.
    stopped = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != host.pw_uid:
                continue
            pid = int(entry.name)
            identity = proc_identity(pid)
            arguments = entry.joinpath('cmdline').read_bytes().decode(errors='replace').rstrip('\0').split('\0')
            if identity and watch_process_argv(arguments) and proc_identity(pid) == identity:
                os.kill(pid, signal.SIGTERM)
                stopped.append((pid, identity))
        except (OSError, ValueError):
            continue
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and any(proc_identity(pid) == identity for pid, identity in stopped):
        time.sleep(.02)


def start_host_watcher(host):
    # i3 does not re-run exec_always on a plain reload, so stopping the observer
    # for an upgrade would leave the host without it. The host would then never
    # enter its session binding mode, and Alt shortcuts would be handled by the
    # host config instead of reaching the active context. Start it through i3's
    # own exec so it reuses the host environment; the lock makes duplicates harmless.
    if os.geteuid() == 0:
        try:
            socket = recovery_socket(host.pw_uid)
        except ValueError:
            return False  # No running host session; nothing to restart.
        command = ['runuser', '-u', host.pw_name, '--', '/usr/bin/env', '-i',
                   f'XDG_RUNTIME_DIR=/run/user/{host.pw_uid}', f'I3SOCK={socket}',
                   'PATH=/usr/local/bin:/usr/bin:/bin', 'i3-msg', 'exec', 'in3 watch']
    else:
        command = ['i3-msg', 'exec', 'in3 watch']
    return subprocess.run(command, capture_output=True, text=True).returncode == 0


def weston_version():
    output = run(['weston', '--version'], capture_output=True, text=True).stdout
    match = re.search(r'\bweston (\d+\.\d+\.\d+)\b', output)
    if not match:
        fail('Could not detect Weston version.')
    return match[1]


def native_weston_module(stem, required=True):
    version = weston_version()
    module = RESOURCES / f'{stem.format(major=version.split(".")[0])}.so'
    metadata = module.with_suffix('.version')
    if module.is_file() and metadata.is_file() and metadata.read_text().strip() == version:
        return module
    if required:
        fail('Missing ' + module.name + ' compatible with Weston ' + version +
             '; run ./install.sh again after installing or updating Weston.')
    return None


def refresh_module(required=True):
    return native_weston_module('weston-refresh-{major}', required)


def root_shell_module(required=True):
    return native_weston_module('weston-root-{major}-shell', required)


def pointer_capture_module(required=True):
    return native_weston_module('weston-pointer-capture-{major}', required)


def install_native_tools(source):
    version = weston_version()
    library = 'libweston-' + version.split('.')[0]
    headers_version = run(['pkg-config', '--modversion', library],
                          capture_output=True, text=True).stdout.strip()
    if headers_version != version:
        fail('libweston headers do not match the installed Weston version.')
    RESOURCES.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='native-build-', dir=RESOURCES) as temporary:
        build = Path(temporary)
        for filename, packages, output, shared in (
                ('weston-refresh.c', [library], f'weston-refresh-{version.split(".")[0]}.so', True),
                ('weston-root-shell.c', [library], f'weston-root-{version.split(".")[0]}-shell.so', True),
                ('weston-pointer-capture.c', [library, 'xcb', 'xcb-xinput'], f'weston-pointer-capture-{version.split(".")[0]}.so', True),
                ('present-rate.c', ['xcb-present', 'xcb'], 'present-rate', False),
                ('pointer-sync.c', ['xcb'], 'pointer-sync', False),
                ('pointer-grab.c', ['xcb'], 'pointer-grab', False)):
            code = source.parent / 'desktop' / filename
            if not code.is_file():
                fail('Missing native installer resource: ' + str(code))
            flags = shlex.split(run(['pkg-config', '--cflags', '--libs', *packages],
                                    capture_output=True, text=True).stdout)
            command = ['cc', '-O2', '-Wall', '-Wextra']
            if shared:
                command += ['-shared', '-fPIC']
            if filename == 'weston-pointer-capture.c':
                command += ['-ldl']
            run([*command, code, '-o', build / output, *flags])
            (build / output).chmod(0o755)
            (build / output).replace(RESOURCES / output)
        module = RESOURCES / f'weston-refresh-{version.split(".")[0]}.so'
        write(module.with_suffix('.version'), version + '\n')
        write((RESOURCES / f'weston-root-{version.split(".")[0]}-shell.so').with_suffix('.version'), version + '\n')
        write((RESOURCES / f'weston-pointer-capture-{version.split(".")[0]}.so').with_suffix('.version'), version + '\n')


def install_packages(packages):
    if UBUNTU:
        run(['apt-get', 'update'])
        run(['apt-get', 'install', '-y', *packages])
    else:
        run(['dnf', 'install', '-y', *packages])


GPU_TOOLS = ['weston', 'Xwayland', 'glxinfo', 'vulkaninfo', 'cc', 'pkg-config']


def desktop_options(args):
    groups = selection(args.import_assets, ASSET_GROUPS)
    extras = selection(args.customize, CUSTOMIZATIONS)
    if args.template not in (None, 'minimal', 'host', 'bundled'):
        fail('Choose minimal, bundled or host for the context template.')
    if groups and args.template != 'host':
        fail('--import-assets requires --template host.')
    if args.configure_i3 is False and (extras - PERSONAL_DEFAULTS.keys() or args.customize == 'none'):
        fail('--no-configure-i3 conflicts with customizations that edit i3.')
    return groups, extras


def configure_desktop(host, source, args, groups, extras):
    directory = ETC / str(host.pw_uid)
    set_template(host, source, args.template, groups)
    if args.configure_i3 or not (directory / 'host.conf').exists():
        write(directory / 'host.conf', host_config(host.pw_uid))
    for key, filename in [('brightness', 'adjust-brightness.sh'), ('asus', 'asus-profile.sh'),
                          ('power', 'power-profile.sh')]:
        if key in extras:
            write(RESOURCES / filename, (source.parent / 'desktop/host/.config/i3' / filename).read_text())
    if 'dpi' in extras:
        write(RESOURCES / 'Xresources', (source.parent / 'desktop/host/.Xresources').read_text())
    if 'flameshot' in extras:
        write(RESOURCES / 'flameshot-window.sh', (source.parent / 'desktop/flameshot-window.sh').read_text())
    if args.configure_i3 or extras - PERSONAL_DEFAULTS.keys() or args.customize == 'none':
        integrate_i3(host, bool(args.configure_i3), sorted(extras) if args.customize else None)
        print('Log back into i3 to activate selected startup programs and shortcuts.')
    assets = {relative: (source.parent / filename).read_text()
              for key, (relative, filename) in PERSONAL_DEFAULTS.items() if key in extras}
    if 'status' in extras and (Path(host.pw_dir) / '.i3status.conf').exists():
        print('Keeping existing .i3status.conf')
        del assets[PERSONAL_DEFAULTS['status'][0]]
    if assets:
        run(['runuser', '-u', host.pw_name, '--', '/usr/bin/python3', '-I', COMMAND, '_assets'],
            input=json.dumps(dict(assets=assets, overwrite=False)), text=True, cwd=host.pw_dir)
    if 'flameshot' in extras:
        configure_capture_user(host)


def install(args):
    host = root_host(args)
    groups, extras = desktop_options(args)
    if not args.skip_packages:
        packages = list(UBUNTU_PACKAGES if UBUNTU else PACKAGES)
        optional = {'redshift': 'redshift', 'media': 'playerctl', 'numlock': 'numlockx',
                    'kitty': 'kitty', 'flameshot': 'flameshot',
                    'polkit': 'policykit-1-gnome' if UBUNTU else 'xfce-polkit',
                    'brightness': 'brightnessctl', 'network': 'network-manager-gnome' if UBUNTU else 'network-manager-applet',
                    'bluetooth': 'blueman', 'autostart': 'dex' if UBUNTU else 'dex-autostart',
                    'lock': 'xss-lock', 'volume': 'pulseaudio-utils'}
        requested = extras | ({'kitty', 'flameshot'} if args.template == 'bundled' else set())
        packages.extend(package for key, package in optional.items() if key in requested and package not in packages)
        if 'lock' in extras and 'i3lock' not in packages:
            packages.append('i3lock')
        install_packages(packages)
    for executable in ['Xephyr', 'i3', 'i3-msg', 'i3status', 'xauth', 'xdpyinfo', 'xprop',
                       'dbus-update-activation-environment', 'ssh-agent', 'systemd-run', 'visudo',
                       'rofi', 'xterm', 'runuser', 'useradd', 'git', 'pkexec', 'chpasswd',
                       'xrdb', 'setxkbmap', 'xrandr', 'setfacl', 'xclip', 'xdotool', 'feh',
                       *([] if UBUNTU else GPU_TOOLS)]:
        if not shutil.which(executable):
            fail(f'Missing dependency: {executable}.')
    source = Path(__file__).resolve()
    if not UBUNTU:
        install_native_tools(source)
    write(COMMAND, source.read_text(), 0o755)
    write(HELPER, '#!/bin/sh\nexec /usr/bin/python3 -I /usr/local/bin/in3 _session "$@"\n', 0o755)
    write(RECOVERY, '#!/bin/sh\nexec /usr/bin/python3 -I /usr/local/bin/in3 _reset-root "$@"\n', 0o755)
    write(POLICY, '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE policyconfig PUBLIC "-//freedesktop//DTD PolicyKit Policy Configuration 1.0//EN" "http://www.freedesktop.org/standards/PolicyKit/1/policyconfig.dtd">
<policyconfig>
  <action id="org.in3ception.configure">
    <description>Manage in3g users and contexts</description>
    <message>Authentication is required to manage users and contexts</message>
    <defaults><allow_any>no</allow_any><allow_inactive>no</allow_inactive><allow_active>auth_admin_keep</allow_active></defaults>
    <annotate key="org.freedesktop.policykit.exec.path">/usr/local/bin/in3</annotate>
    <annotate key="org.freedesktop.policykit.exec.argv1">_admin</annotate>
  </action>
</policyconfig>
''')
    directory = ETC / str(host.pw_uid)
    (directory / 'contexts').mkdir(parents=True, exist_ok=True)
    configure_desktop(host, source, args, groups, extras)
    # Only these literal actions/context IDs are authorized; no wildcard args.
    refresh_sudoers(host)
    print('Installed. Run in3 menu from a host terminal to manage desktops.')
    print('Graphical account changes need a running Polkit agent. You can also use sudo in3 add.')


def refresh_sudoers(host):
    commands = [f'{HELPER} {action} {ctx["id"]}'
                for ctx in contexts(host.pw_uid) for action in ('start', 'stop')]
    path = Path('/etc/sudoers.d') / f'in3ception-{host.pw_uid}'
    text = '# Managed by in3\n'
    terminal = '/usr/local/libexec/in3/terminal'
    if Path(terminal).is_file():
        commands += [f'{terminal} {ctx["id"]}' for ctx in contexts(host.pw_uid)]
    if commands:
        text += f'{host.pw_name} ALL=(root) NOPASSWD: ' + ', '.join(commands) + '\n'
    # Context users may recover navigation, never run arbitrary host commands.
    users = sorted({host.pw_name, *(ctx['user'] for ctx in contexts(host.pw_uid))})
    text += ', '.join(users) + f' ALL=(root) NOPASSWD: {RECOVERY} {host.pw_uid}\n'
    candidate = ETC / str(host.pw_uid) / 'sudoers.candidate'
    write(candidate, text, 0o440)
    try:
        run(['visudo', '-cf', candidate])
        write(path, text, 0o440)
    finally:
        candidate.unlink(missing_ok=True)


def prompt(label, default):
    result = input(f'{label} [{default}]: ').strip()
    return result if result else default


def configure_git(target, field, value):
    # pkexec starts in root's home. Git must not inherit that cwd or root's settings.
    run(['runuser', '-u', target.pw_name, '--', 'env', '-i',
         'PATH=/usr/local/bin:/usr/bin:/bin', f'HOME={target.pw_dir}',
         f'USER={target.pw_name}', f'LOGNAME={target.pw_name}',
         f'XDG_CONFIG_HOME={target.pw_dir}/.config', 'LANG=C.UTF-8',
         'git', 'config', '--global', field.replace('git_', 'user.'), value],
        cwd=target.pw_dir)


def configure_capture_user(target):
    # User-controlled home/config paths must never be written as root.
    run(['runuser', '-u', target.pw_name, '--', '/usr/bin/env', '-i',
         'PATH=/usr/local/bin:/usr/bin:/bin', f'HOME={target.pw_dir}',
         '/usr/bin/python3', '-I', COMMAND, '_configure-flameshot'],
        cwd=target.pw_dir, timeout=20, capture_output=True, text=True)


def legacy_capture_config(text):
    """Set one Qt INI key, preserving unrelated preferences and comments."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.strip() == '[General]'), None)
    if start is None:
        return text + ('\n' if text and not text.endswith('\n') else '') + '[General]\nuseX11LegacyScreenshot=true\n'
    end = next((i for i in range(start + 1, len(lines)) if lines[i].lstrip().startswith('[')), len(lines))
    keys = [i for i in range(start + 1, end) if re.match(r'\s*useX11LegacyScreenshot\s*=', lines[i])]
    if keys:
        for i in keys:
            lines[i] = 'useX11LegacyScreenshot=true\n'
    else:
        if end and not lines[end - 1].endswith('\n'):
            lines[end - 1] += '\n'
        lines.insert(end, 'useX11LegacyScreenshot=true\n')
    return ''.join(lines)


def configure_flameshot(args):
    if os.geteuid() == 0:
        fail('Configure Flameshot as the context user without sudo.')
    if not shutil.which('flameshot'):
        return
    # 14 defaults to portals even on X11 and does not fall back when no portal
    # exists. Older releases use X11 directly and reject this unknown INI key.
    version = run(['flameshot', '--version'], env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                  capture_output=True, text=True, timeout=10).stdout
    match = re.search(r'Flameshot\s+v?(\d+)\.', version)
    if not match or int(match[1]) < 14:
        return
    directory = Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config')))
    path = directory / 'flameshot/flameshot.ini'
    original = path.read_text() if path.exists() else ''
    changed = legacy_capture_config(original)
    if changed != original:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(changed)


def read_wallpaper(args):
    # Runs as the host, never root: private images do not grant arbitrary
    # privileged file reads. O_NONBLOCK also prevents blocking on a FIFO.
    fd = os.open(args.path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as image:
        if not stat.S_ISREG(os.fstat(image.fileno()).st_mode):
            fail('Wallpaper must be a regular file.')
        data = image.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        fail('Wallpaper exceeds the 32 MiB limit.')
    if not (data.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a', b'BM')) or
            (data.startswith(b'RIFF') and data[8:12] == b'WEBP')):
        fail('Unsupported wallpaper format: use PNG, JPEG, WebP, GIF or BMP.')
    sys.stdout.buffer.write(data)


def store_wallpaper(host, ctx):
    destination = ETC / str(host.pw_uid) / 'wallpapers' / (ctx['id'] + '.image')
    if not ctx.get('wallpaper'):
        destination.unlink(missing_ok=True)
        return
    result = run(['runuser', '-u', host.pw_name, '--', '/usr/bin/python3', '-I', COMMAND,
                  '_read-wallpaper', ctx['wallpaper']], cwd=host.pw_dir,
                 capture_output=True, timeout=20)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # The parent belongs to root, unlike either user's writable home.
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as image:
        temporary = Path(image.name)
        image.write(result.stdout)
    try:
        temporary.chmod(0o600)
        run(['setfacl', '-m', f'u:{ctx["user"]}:r--', temporary])
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def apply_wallpaper(uid, ctx, target, auth):
    image = ETC / str(uid) / 'wallpapers' / (ctx['id'] + '.image')
    command = ['feh', '--no-fehbg', '--bg-fill', str(image)] if ctx.get('wallpaper') else [
        'xsetroot', '-solid', '#000000']
    run(['runuser', '-u', target.pw_name, '--', '/usr/bin/env', '-i',
         'PATH=/usr/local/bin:/usr/bin:/bin', f'HOME={target.pw_dir}',
         f'DISPLAY=:{ctx["display"]}', f'XAUTHORITY={auth}', *command],
        cwd=target.pw_dir, timeout=20, capture_output=True)


def change_wallpaper(host, ctx, path):
    changed = validate(dict(ctx, wallpaper=path))
    store_wallpaper(host, changed)
    write(ETC / str(host.pw_uid) / 'contexts' / (ctx['id'] + '.json'), json.dumps(changed, indent=2) + '\n')
    if service_active(host.pw_uid, ctx['id']):
        target = pwd.getpwnam(ctx['user'])
        auth = Path('/run/in3ception') / str(host.pw_uid) / ctx['id'] / 'Xauthority'
        apply_wallpaper(host.pw_uid, changed, target, auth)


def add(args):
    host = root_host(args)
    directory = ETC / str(host.pw_uid)
    if not (directory / 'contexts').is_dir():
        fail('Run install first.')
    name = args.context or identifier(prompt('Context ID', 'test'))
    identifier(name)
    existing = contexts(host.pw_uid)
    old = next((c for c in existing if c['id'] == name), None)
    if old and not args.update:
        fail('Context already exists. Use --update to edit it.')
    used_displays = {c['display'] for c in existing}
    display = next(n for n in range(100, 60000) if n not in used_displays)
    used_ws = {c['workspace'] for c in existing}
    workspace = next(n for n in range(89, 10000) if n not in used_ws)
    defaults = dict(id=name, name=name.upper(), user=f'ctx-{name}', display=display,
                    workspace=workspace, geometry='auto', color='#285577',
                     key=next_context_key(existing), browser='none', autostart=False,
                    backend=DEFAULT_BACKEND, gpu='auto', refresh='auto', linger=False)
    if old:
        defaults.update(old)
        defaults['backend'] = old.get('backend', 'xephyr')
    interactive = args.context is None
    labels = {'name': 'Display name', 'user': 'Unix user', 'display': 'Display',
              'workspace': 'Host workspace', 'geometry': 'Resolution',
              'color': 'Color',
              'key': 'Ctrl+Super shortcut (2–9 or 0; 1: HOST; blank: none)',
              'browser': 'Startup browser (none/firefox/chromium/google-chrome-stable)'}
    ctx = defaults.copy()
    for field, label in labels.items():
        value = getattr(args, field)
        if value is None:
            value = prompt(label, str(defaults[field])) if interactive else defaults[field]
        ctx[field] = int(value) if field in ('display', 'workspace') else value
    for field, label in [('backend', 'Graphics backend (xephyr/weston)'),
                         ('gpu', 'Application GPU (auto/nvidia)')]:
        value = getattr(args, field, None)
        ctx[field] = value if value is not None else (
            prompt(label, defaults[field]) if interactive else defaults[field])
    value = getattr(args, 'refresh', None)
    if value is None:
        value = prompt('GPU refresh rate (auto or Hz)', str(defaults['refresh'])) if interactive else defaults['refresh']
    ctx['refresh'] = parse_refresh(value)
    wallpaper = getattr(args, 'wallpaper', None)
    ctx['wallpaper'] = wallpaper if wallpaper is not None else defaults.get('wallpaper', '')
    if args.autostart is not None:
        ctx['autostart'] = args.autostart
    elif interactive:
        ctx['autostart'] = prompt('Preload at login (y/n)', 'n').lower() == 'y'
    ctx['clipboard'] = getattr(args, 'clipboard', None)
    if ctx['clipboard'] is None:
        ctx['clipboard'] = defaults.get('clipboard', bool(old))
    ctx['linger'] = getattr(args, 'linger', None)
    if ctx['linger'] is None:
        ctx['linger'] = (prompt('Linger: keep services after logout (y/n)',
                               'y' if defaults['linger'] else 'n') == 'y'
                         if interactive else defaults['linger'])
    ctx['key_configured'] = True
    if ctx['key'] == '1':
        fail('Ctrl+Super+1 is reserved for HOST. Choose 2–9, 0 or no shortcut.')
    validate(ctx)
    if UBUNTU and ctx['backend'] != 'xephyr':
        fail('Ubuntu supports Xephyr only. Use --backend xephyr --gpu auto.')
    if old and ctx['user'] != old['user']:
        fail('Cannot change the user of an existing context.')
    for c in existing:
        if c['id'] == name:
            continue
        for field in ('user', 'display', 'workspace', 'key'):
            if ctx[field] and ctx[field] == c[field]:
                fail(f'{field} already assigned to context {c["id"]}.')
    # A Unix identity belongs to exactly one context, even across hosts.
    for file in ETC.glob('*/contexts/*.json'):
        c = json.loads(file.read_text())
        if c['user'] == ctx['user'] and file != directory / 'contexts' / f'{name}.json':
            fail('User already assigned to another context or host.')
        if c['display'] == ctx['display'] and file != directory / 'contexts' / f'{name}.json':
            fail('Display already assigned to another host.')
    if old and service_active(host.pw_uid, name):
        fail('Run in3 stop before editing this session.')
    try:
        target = pwd.getpwnam(ctx['user'])
        if not old and not args.use_existing_user:
            fail(f'User {ctx["user"]} already exists. Select Use existing account '
                 'to finish setup (CLI: --use-existing-user).')
    except KeyError:
        run(['useradd', '-m', '-s', '/bin/bash', ctx['user']])
        target = pwd.getpwnam(ctx['user'])
    if target.pw_uid == 0 or target.pw_uid == host.pw_uid or target.pw_uid < 1000:
        fail('Target must be a regular user distinct from the host.')
    home = Path(target.pw_dir)
    if not home.is_dir():
        fail('Target user has no valid home directory.')
    home.chmod(0o700)
    if ctx.get('wallpaper') != (old or {}).get('wallpaper'):
        store_wallpaper(host, ctx)
    # Create identity directories as the target user, never root in a writable home.
    run(['runuser', '-u', target.pw_name, '--', 'sh', '-c',
         'umask 077; mkdir -p "$HOME/.ssh" "$HOME/.aws" "$HOME/src"',],
        env={'HOME': str(home), 'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'}, cwd=home)
    for field in ('git_name', 'git_email'):
        value = getattr(args, field)
        if interactive:
            value = prompt(field.replace('_', ' '), value or '')
        if value:
            configure_git(target, field, value)
            ctx[field] = value
    if args.password or (interactive and prompt('Set password (y/n)', 'n').lower() == 'y'):
        run(['passwd', target.pw_name])
    # Preserve custom per-context configs on updates unless explicitly reset.
    config = directory / 'i3' / f'{name}.conf'
    if not config.exists() or args.reset_i3:
        configure_inner(host, target, ctx, args.reset_i3)
    run(['loginctl', 'enable-linger' if ctx['linger'] else 'disable-linger', target.pw_name])
    write(directory / 'contexts' / f'{name}.json', json.dumps(ctx, indent=2) + '\n')
    write(directory / 'host.conf', host_config(host.pw_uid))
    refresh_sudoers(host)
    if args.configure_i3:
        integrate_i3(host)
    print(f'Context {name}: {target.pw_name}, :{ctx["display"]}, workspace {ctx["workspace"]}, '
          f'backend {ctx["backend"]}, GPU {ctx["gpu"]}.')
    print('Run: in3 start ' + name + '. Reload i3 if using in3 shortcuts.')


def unit_name(uid, name):
    return f'in3ception-{uid}-{identifier(name)}.service'


def service_active(uid, name):
    return subprocess.run(['systemctl', 'is-active', '--quiet', unit_name(uid, name)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def audio_proxy(args):
    """Forward Pulse streams as the host; clients must disable SHM/memfd."""
    def forward(client):
        with client, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
            try:
                upstream.connect(args.upstream)
                peers = {client: upstream, upstream: client}
                while peers:
                    ready, _, _ = select.select(list(peers), [], [])
                    for source in ready:
                        data = source.recv(65536)
                        if not data:
                            peers[source].shutdown(socket.SHUT_WR)
                            del peers[source]
                        else:
                            peers[source].sendall(data)
            except OSError:
                return
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(args.socket)
        # Only the host and the explicit context ACL can traverse the directory.
        os.chmod(args.socket, 0o666)
        listener.listen(16)
        while True:
            client, _ = listener.accept()
            threading.Thread(target=forward, args=(client,), daemon=True).start()


def audio_unit(uid, ctx):
    return f'in3ception-audio-{uid}-{ctx["id"]}.service'


def stop_audio(uid, ctx, parent):
    result = subprocess.run(['systemctl', 'stop', audio_unit(uid, ctx)],
                            capture_output=True, text=True, env=dict(os.environ, LC_ALL='C'))
    if result.returncode and 'not loaded' not in result.stderr:
        fail(result.stderr.strip())
    shutil.rmtree(parent / ('audio-' + ctx['id']), ignore_errors=True)


def start_audio(uid, ctx, target, directory):
    host = pwd.getpwuid(uid)
    upstream = Path(f'/run/user/{uid}/pulse/native')
    bridge = directory.parent / ('audio-' + ctx['id'])
    stop_audio(uid, ctx, directory.parent)
    endpoint = bridge / 'native'
    client_config = directory / 'pulse-client.conf'
    write(client_config, f'default-server = unix:{endpoint}\nautospawn = no\n'
          'enable-shm = no\nenable-memfd = no\n', 0o600, target)
    # SDL can otherwise select the context's device-less PipeWire (also used
    # for screen capture), instead of the Pulse bridge. Cover SDL 2 and SDL 3.
    audio_env = [f'PULSE_SERVER=unix:{endpoint}', f'PULSE_CLIENTCONFIG={client_config}',
                 'SDL_AUDIODRIVER=pulseaudio', 'SDL_AUDIO_DRIVER=pulseaudio']
    if not upstream.is_socket():
        print('in3: host audio unavailable. Start PipeWire/PulseAudio and restart the context.',
              file=sys.stderr)
        return audio_env
    bridge.mkdir(mode=0o700)
    os.chown(bridge, host.pw_uid, host.pw_gid)
    run(['setfacl', '-m', f'u:{target.pw_uid}:rx', bridge])
    # The server sees the host UID. No host runtime/home ACLs or cookies are exposed.
    run(['systemd-run', '--quiet', '--collect', '--unit', audio_unit(uid, ctx),
         '--property', 'Type=exec', '--property', 'KillMode=control-group',
         '--uid', host.pw_name, '--gid', str(host.pw_gid),
         '/usr/bin/python3', '-I', COMMAND, '_audio', str(upstream), str(endpoint)])
    deadline = time.monotonic() + 5
    while not endpoint.is_socket():
        if time.monotonic() >= deadline:
            fail('Audio bridge did not respond. Check journalctl -u ' + audio_unit(uid, ctx))
        time.sleep(.05)
    return audio_env


def session(args):
    if os.geteuid() != 0 or not os.environ.get('SUDO_UID', '').isdigit():
        fail('Run the helper via sudo from the host account.')
    uid = int(os.environ['SUDO_UID'])
    ctx = context_for(uid, args.context)
    target = pwd.getpwnam(ctx['user'])
    if target.pw_uid < 1000 or target.pw_uid == uid:
        fail('Invalid target user.')
    parent = Path('/run/in3ception') / str(uid)
    parent.mkdir(parents=True, exist_ok=True)
    parent.parent.chmod(0o755)
    parent.chmod(0o755)
    with lock(parent):
        session_locked(args, uid, ctx, target, parent / ctx['id'])


def start_user_manager(target):
    # Each identity uses its own systemd user bus, never the host's bus or a
    # second dbus-run-session bus that cannot manage user services.
    run(['systemctl', 'start', f'user@{target.pw_uid}.service'])
    directory = Path(f'/run/user/{target.pw_uid}')
    if not directory.is_dir() or directory.stat().st_uid != target.pw_uid:
        fail('User runtime/bus unavailable for ' + target.pw_name)
    # user@ can become ready just before its D-Bus socket activation completes.
    for _ in range(100):
        if (directory / 'bus').is_socket():
            break
        time.sleep(.05)
    else:
        fail('User runtime/bus unavailable for ' + target.pw_name)
    return directory


def session_locked(args, uid, ctx, target, directory):
    unit = unit_name(uid, ctx['id'])
    if args.action == 'stop':
        result = subprocess.run(['systemctl', 'stop', unit], capture_output=True, text=True,
                                env=dict(os.environ, LC_ALL='C'))
        if result.returncode and 'not loaded' not in result.stderr:
            fail(result.stderr.strip())
        stop_audio(uid, ctx, directory.parent)
        shutil.rmtree(directory, ignore_errors=True)
        return
    cookie = sys.stdin.readline(100).strip()
    if not re.fullmatch(r'[0-9a-f]{32}', cookie):
        fail('Invalid X cookie.')
    if service_active(uid, ctx['id']):
        fail('Inner session already running. Stop it before restarting.')
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)
    # root owns parents; target can only modify its leaf runtime directory.
    shutil.rmtree(directory)
    directory.mkdir(mode=0o700)
    auth = directory / 'Xauthority'
    write(auth, '', 0o600, target)
    os.chown(directory, target.pw_uid, target.pw_gid)
    run(['runuser', '-u', target.pw_name, '--', 'xauth', '-q', '-f', auth],
        input=f'add :{ctx["display"]} . {cookie}\n', text=True, cwd=target.pw_dir)
    config = ETC / str(uid) / 'i3' / f'{ctx["id"]}.conf'
    try:
        runtime_dir = start_user_manager(target)
        audio_env = start_audio(uid, ctx, target, directory)
        environment = ['PATH=/usr/local/bin:/usr/bin:/bin',
                       f'HOME={target.pw_dir}', f'USER={target.pw_name}', f'LOGNAME={target.pw_name}',
                       f'DISPLAY=:{ctx["display"]}', f'XAUTHORITY={auth}',
                       f'XDG_RUNTIME_DIR={runtime_dir}',
                       f'DBUS_SESSION_BUS_ADDRESS=unix:path={runtime_dir}/bus', 'XDG_SESSION_TYPE=x11',
                       'XDG_CURRENT_DESKTOP=i3', f'IN3_CONTEXT={ctx["name"]}', 'LANG=C.UTF-8', *audio_env]
        gpu_env = gpu_environment(ctx)
        environment += [f'{key}={value}' for key, value in gpu_env.items()]
        if ctx.get('backend') == 'weston':
            probe = run(['runuser', '-u', target.pw_name, '-G', 'render', '--',
                         '/usr/bin/env', '-i', *environment, 'glxinfo', '-B'],
                        cwd=target.pw_dir, capture_output=True, text=True, timeout=20)
            write(directory / 'gpu-info.log', probe.stdout, 0o600, target)
            renderer = re.search(r'^OpenGL renderer string: (.+)$', probe.stdout, re.M)
            if not renderer or re.search(r'llvmpipe|softpipe|swrast|software', renderer[1], re.I):
                fail('GPU context lacks accelerated OpenGL. Check drivers and render permissions.')
            if ctx.get('gpu') == 'nvidia' and 'NVIDIA' not in renderer[1]:
                fail('Could not select NVIDIA. Check driver and PRIME offload.')
            print(f'{ctx["id"]}: OpenGL — {renderer[1]}', flush=True)
        if ctx.get('wallpaper'):
            apply_wallpaper(uid, ctx, target, auth)
        # D-Bus/systemd-activated GUI clients also need this user's X display
        # and audio bridge. Import only explicit context variables, not root/host env.
        run(['runuser', '-u', target.pw_name, '--', '/usr/bin/env', '-i', *environment,
             'dbus-update-activation-environment', '--systemd', 'DISPLAY', 'XAUTHORITY',
             'XDG_SESSION_TYPE', 'XDG_CURRENT_DESKTOP', 'IN3_CONTEXT',
               *[entry.split('=', 1)[0] for entry in audio_env], *gpu_env], cwd=target.pw_dir)
        run(['systemd-run', '--quiet', '--collect', '--unit', unit,
             '--property', 'Type=exec', '--property', 'KillMode=control-group',
              '--property', 'SupplementaryGroups=video render' if ctx.get('backend') == 'weston'
              else 'SupplementaryGroups=video',
             '--property', 'TimeoutStopSec=10', '--uid', target.pw_name,
             '--gid', str(target.pw_gid), '--working-directory', target.pw_dir,
             '/usr/bin/env', '-i', *environment, 'ssh-agent', 'i3', '-c', config])
    except Exception:
        stop_audio(uid, ctx, directory.parent)
        shutil.rmtree(directory, ignore_errors=True)
        raise


def runtime():
    base = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
    if not base.is_dir() or base.stat().st_uid != os.getuid():
        fail('Missing user runtime. Run from the graphical host session.')
    directory = base / 'in3ception'
    directory.mkdir(mode=0o700, exist_ok=True)
    directory.chmod(0o700)
    return directory


@contextlib.contextmanager
def lock(directory):
    with (directory / 'lock').open('a') as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def proc_identity(pid):
    try:
        text = Path(f'/proc/{pid}/stat').read_text()
        tail = text.rsplit(')', 1)[1].split()
        if tail[0] == 'Z':
            return None
        return tail[19]  # starttime, field 22; names can contain spaces/parentheses
    except (OSError, IndexError):
        return None


def xephyr_alive(directory):
    # Legacy filename retained for existing sessions. For GPU it identifies
    # the host-owned supervisor, which exits if Weston or Xwayland dies.
    try:
        state = json.loads((directory / 'xephyr.json').read_text())
        pid = state['pid']
        if (type(pid) is not int or pid <= 1 or
                Path(f'/proc/{pid}').stat().st_uid != os.getuid()):
            return False
        return proc_identity(pid) == state['starttime'] and state['starttime'] is not None
    except (OSError, ValueError, KeyError):
        return False


def i3_message(message):
    result = run(['i3-msg', message], capture_output=True, text=True)
    if not all(item.get('success') for item in json.loads(result.stdout)):
        fail('i3 rejected command: ' + result.stdout.strip())


def host_workspaces():
    return json.loads(run(['i3-msg', '-t', 'get_workspaces'], capture_output=True, text=True).stdout)


def context_workspace(ctx):
    label = workspace_label(ctx)
    for workspace in host_workspaces():
        if workspace['num'] == ctx['workspace'] and workspace['name'] != label:
            i3_message(f'rename workspace {quoted(workspace["name"])} to {quoted(label)}')
            break
    # The imported config enables workspace_auto_back_and_forth. Enter must
    # remain idempotent, rather than switching back when the workspace is focused.
    i3_message(f'workspace --no-auto-back-and-forth {quoted(label)}')


def attach_context(ctx, background=False):
    if not background:
        context_workspace(ctx)
    criteria = window_criteria(ctx)
    i3_message(f'{criteria} floating disable')
    i3_message(f'{criteria} border pixel 0')
    i3_message(f'{criteria} move --no-auto-back-and-forth container to workspace {quoted(workspace_label(ctx))}')
    if not background:
        context_workspace(ctx)
    i3_message(f'{criteria} fullscreen enable')
    if not background:
        i3_message(f'{criteria} focus')
    for node in tree_nodes(host_tree()):
        if node.get('window_properties', {}).get('instance') == f'in3-{ctx["id"]}':
            sync_context_monitor(ctx, node)
            sync_context_pointer(ctx, node)
            break


def initial_geometry(ctx, background=False):
    if ctx['geometry'] != 'auto':
        return ctx['geometry']
    workspaces = host_workspaces()
    target = next((ws for ws in workspaces if ws['name'] == workspace_label(ctx)), None)
    if target is None and background:
        target = next((ws for ws in workspaces if ws['focused']), None)
    if target:
        outputs = json.loads(run(['i3-msg', '-t', 'get_outputs'], capture_output=True, text=True).stdout)
        rect = next((output['rect'] for output in outputs if output['name'] == target['output']),
                    target['rect'])
        if rect['width'] >= 160 and rect['height'] >= 160:
            return f'{rect["width"]}x{rect["height"]}'
    fail('Could not determine context workspace size.')


def initial_refresh(ctx, live=False):
    workspaces = host_workspaces()
    workspace = next((ws for ws in workspaces if ws['name'] == workspace_label(ctx)), None)
    if workspace is None:
        workspace = next((ws for ws in workspaces if ws.get('focused')), None)
    # Reduce refresh only after startup: the workspace is initially invisible.
    if live and workspace is not None and not workspace.get('visible', True):
        return HIDDEN_REFRESH_MHZ
    desired_output = workspace.get('output') if workspace else None
    listing = run(['xrandr', '--current'], capture_output=True, text=True).stdout
    active = {}
    output = None
    primary = None
    for line in listing.splitlines():
        connected = re.match(r'^(\S+) connected\b(.*)', line)
        if connected:
            output = connected[1]
            if 'primary' in connected[2].split():
                primary = output
        elif line and not line[0].isspace():
            output = None
        elif output:
            for token in line.split()[1:]:
                if '*' in token:
                    active[output] = round(float(token.rstrip('*+')) * 1000)
    available = active.get(desired_output) or active.get(primary) or next(iter(active.values()), None)
    if not available or not 10000 <= available <= 600000:
        fail('Could not determine active host monitor refresh rate.')
    selected = ctx.get('refresh', 'auto')
    if selected == 'auto':
        return available
    if live:
        return min(selected * 1000, available)
    if selected * 1000 > available + 1000:
        fail(f'Context requests {selected} Hz but host monitor runs at {available / 1000:g} Hz; '
             'adjust the host monitor mode first.')
    return selected * 1000


def display_refresh(ctx, directory):
    try:
        value = json.loads((directory / 'xephyr.json').read_text()).get('refresh_mhz')
        if type(value) is int and 10000 <= value <= 600000:
            return value
    except (OSError, ValueError):
        pass
    selected = ctx.get('refresh', 'auto')
    return selected * 1000 if type(selected) is int else 60000


def sync_gpu_refresh(ctx, directory):
    """Request a live clock change; publish only the compositor's acknowledged Hz."""
    request = directory / 'refresh-mhz'
    if not request.exists():
        return  # Older running compositor, or one without the refresh module.
    selected = initial_refresh(ctx, live=True)
    if request.read_text().strip() != str(selected):
        write(request, str(selected) + '\n', 0o600)
    render = directory / 'render-state'
    if render.exists():
        # Visibility, not focus: another monitor can still show this workspace.
        # An unknown workspace must remain usable (startup/moves/recovery).
        workspace = next((ws for ws in host_workspaces()
                          if ws['name'] == workspace_label(ctx)), None)
        rendering = '0' if workspace is not None and not workspace.get('visible', True) else '1'
        if render.read_text().strip() != rendering:
            write(render, rendering + '\n', 0o600)
        try:
            acknowledged = (directory / 'render-applied').read_text().strip()
        except OSError:
            acknowledged = ''
    else:
        acknowledged = ''  # Older running compositor: keep the 10 Hz fallback.
    try:
        applied = int((directory / 'refresh-applied').read_text())
    except (OSError, ValueError):
        return
    if not 10000 <= applied <= 600000:
        return
    state_path = directory / 'xephyr.json'
    if state_path.exists():
        state = json.loads(state_path.read_text())
        suspended = acknowledged == '0'
        if state.get('refresh_mhz') != applied or (acknowledged in ('0', '1') and
                                                  state.get('graphics_suspended') != suspended):
            state['refresh_mhz'] = applied
            if acknowledged in ('0', '1'):
                state['graphics_suspended'] = suspended
            write(state_path, json.dumps(state), 0o600)


def host_tree():
    return json.loads(run(['i3-msg', '-t', 'get_tree'], capture_output=True, text=True).stdout)


def tree_nodes(node):
    yield node
    for child in node.get('nodes', []) + node.get('floating_nodes', []):
        yield from tree_nodes(child)


def sync_host_mode(tree):
    focused = next((node for node in tree_nodes(tree) if node.get('focused')), {})
    props = focused.get('window_properties', {})
    ids = {f'in3-{ctx["id"]}' for ctx in contexts(os.getuid())}
    nested = nested_window(props) and props.get('instance') in ids
    current = json.loads(run(['i3-msg', '-t', 'get_binding_state'], capture_output=True, text=True).stdout)['name']
    if current not in ('default', SESSION_MODE):
        return  # Respect resize, shutdown, redshift and other explicit user modes.
    desired = SESSION_MODE if nested else 'default'
    if current != desired:
        i3_message('mode ' + quoted(desired))


def sync_context_pointer(ctx, node):
    tool = RESOURCES / 'pointer-sync'
    if ctx.get('backend') == 'weston' and node.get('focused') and tool.is_file():
        run([tool, str(node['window'])], capture_output=True, text=True, timeout=2)


def sync_context_monitor(ctx, node):
    rect = node.get('window_rect', {})
    width, height = rect.get('width', 0), rect.get('height', 0)
    auth = runtime() / ctx['id'] / 'Xauthority'
    if width < 160 or height < 160 or not auth.exists():
        return False
    # Xephyr updates its framebuffer on resize, but its automatic RandR output
    # can retain the original dimensions. i3 uses monitor geometry for its bar.
    geometry = f'{width}/{max(1, round(width * 25.4 / 96))}x{height}/{max(1, round(height * 25.4 / 96))}+0+0'
    env = dict(PATH='/usr/bin:/bin', DISPLAY=f':{ctx["display"]}', XAUTHORITY=str(auth))
    name = f'in3-{ctx["id"]}'
    def randr(*options):
        result = subprocess.run(['xrandr', *options], env=env,
                                capture_output=True, text=True, timeout=2)
        if result.returncode:
            fail('Could not adjust monitor for ' + ctx['id'] + ': ' + result.stderr.strip())
        return result.stdout
    if ctx.get('backend') == 'weston':
        # Xwayland rootful exposes a synthetic RandR output. Do not apply
        # Xephyr's --setmonitor/default workaround to a Wayland output.
        listing = randr('--current')
        output = re.search(r'^(XWAYLAND\d+) connected', listing, re.M)
        if not output:
            fail('Could not find rootful RandR output for ' + ctx['id'])
        output_name = output[1]
        section = listing[output.end():].split('\n')
        modes = []
        rate = display_refresh(ctx, auth.parent)
        mode = f'in3-{ctx["id"]}-{width}x{height}-{rate}'
        for line in section[1:]:
            if line and not line[0].isspace():
                break
            fields = line.split()
            if fields:
                modes.append(fields[0])
                if '*' in line and fields[0] == mode:
                    return True
        # Built-in Xwayland modes can remain at ~60 Hz despite the compositor
        # clock. Match dimensions AND rate with an owned virtual modeline.
        if mode not in modes:
            htotal, vtotal = width + 32, height + 12
            randr('--newmode', mode, f'{htotal * vtotal * rate / 1000000000:.6f}',
                  str(width), str(width + 8), str(width + 16), str(htotal),
                  str(height), str(height + 1), str(height + 4), str(vtotal))
            randr('--addmode', output_name, mode)
        randr('--output', output_name, '--mode', mode)
        # Keep only the active custom mode owned by this context.
        for old_mode in modes:
            if old_mode.startswith(f'in3-{ctx["id"]}-') and old_mode != mode:
                randr('--delmode', output_name, old_mode)
                randr('--rmmode', old_mode)
        return True
    monitors = randr('--listmonitors')
    for line in monitors.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 3 and fields[1].lstrip('+*') == name:
            if fields[2] == geometry:
                return True
            # Xephyr rejects RRSetMonitor for an existing monitor name. Replace
            # only the monitor managed by us; never delete an unrelated monitor.
            randr('--delmonitor', name)
            break
    randr('--setmonitor', name, geometry, 'default')
    return True


def go_host(args):
    remember_host_workspace()
    path = runtime() / 'host-workspace.txt'
    name = path.read_text() if path.exists() else '0: HOST'
    if name not in {ws['name'] for ws in host_workspaces()}:
        name = '0: HOST'
    i3_message('workspace --no-auto-back-and-forth ' + quoted(name))
    i3_message('mode "default"')


def recovery_host(args):
    """Resolve only hosts registered for this Unix user, not inherited DISPLAY."""
    caller = pwd.getpwuid(os.getuid())
    matches = []
    for directory in ETC.iterdir():
        if not directory.name.isdigit():
            continue
        uid = int(directory.name)
        host = pwd.getpwuid(uid)
        if caller.pw_uid == uid or any(ctx['user'] == caller.pw_name for ctx in contexts(uid)):
            if not args.host_user or args.host_user == host.pw_name:
                matches.append(host)
    if len(matches) != 1:
        fail('Could not identify a unique registered host. Use in3 reset --host-user USER.')
    return matches[0]


def reset_navigation(args):
    host = recovery_host(args)
    if host.pw_uid == os.getuid():
        reset_host(args)
    else:
        run(['sudo', '-n', RECOVERY, str(host.pw_uid)])


def reset_root(args):
    if os.geteuid() != 0:
        fail('Recovery helper requires sudo.')
    host = pwd.getpwuid(args.uid)
    if host.pw_uid == 0 or not (ETC / str(host.pw_uid) / 'host.conf').is_file():
        fail('Unregistered host.')
    caller = os.environ.get('SUDO_USER')
    if caller and caller not in {host.pw_name, *(ctx['user'] for ctx in contexts(host.pw_uid))}:
        fail('User does not belong to this host.')
    # No display, socket or executable supplied by a context crosses this boundary.
    run(['runuser', '-u', host.pw_name, '--', 'env', '-i',
         'PATH=/usr/local/bin:/usr/bin:/bin', f'HOME={host.pw_dir}',
         f'USER={host.pw_name}', f'XDG_RUNTIME_DIR=/run/user/{host.pw_uid}',
         '/usr/bin/python3', '-I', COMMAND, '_reset-host'], cwd=host.pw_dir)


def recovery_socket(uid):
    sockets = []
    for path in (Path('/run/user') / str(uid) / 'i3').glob('ipc-socket.*'):
        try:
            info = path.lstat()
            if info.st_uid != uid or not stat.S_ISSOCK(info.st_mode):
                continue
            result = subprocess.run(['i3-msg', '-s', str(path), '-t', 'get_version'],
                                    capture_output=True, text=True, timeout=2)
            if result.returncode == 0:
                sockets.append(path)
        except (OSError, subprocess.TimeoutExpired):
            continue
    if len(sockets) != 1:
        fail('Could not identify a single active i3 host. Sessions unchanged.')
    return sockets[0]


def reset_host(args):
    if os.geteuid() == 0:
        fail('Run i3 recovery as the host user.')
    host = pwd.getpwuid(os.getuid())
    path = recovery_socket(host.pw_uid)
    # Recover the graphical environment even from SSH/TTY or a nested terminal.
    pid = path.name.removeprefix('ipc-socket.')
    proc = Path('/proc') / pid
    if not pid.isdigit() or proc.stat().st_uid != host.pw_uid:
        fail('Could not identify the host i3 process.')
    environment = dict(item.split('=', 1) for item in proc.joinpath('environ').read_bytes().decode().split('\0')
                       if '=' in item)
    for key in ('DISPLAY', 'XAUTHORITY'):
        os.environ.pop(key, None)
        if key in environment:
            os.environ[key] = environment[key]
    os.environ['I3SOCK'] = str(path)
    os.environ['XDG_RUNTIME_DIR'] = f'/run/user/{host.pw_uid}'
    # Only terminate our selector popup, which can hold an X11 keyboard grab.
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != host.pw_uid:
                continue
            identity = proc_identity(int(entry.name))
            argv = entry.joinpath('cmdline').read_bytes().decode(errors='replace').rstrip('\0').split('\0')
            popup = str(runtime() / 'switch-rofi.pid')
            if (argv and Path(argv[0]).name == 'rofi' and
                    any(argv[i:i + 2] == ['-pid', popup] for i in range(len(argv) - 1)) and
                    identity and proc_identity(int(entry.name)) == identity):
                os.kill(int(entry.name), signal.SIGTERM)
        except (OSError, ValueError):
            continue
    stop_installed_watchers(host)
    i3_message('mode "default"')
    i3_message('workspace --no-auto-back-and-forth "0: HOST"')
    i3_message('reload')
    start_host_watcher(host)
    i3_message('mode "default"')
    print('Navigation reset: HOST, normal mode, configuration reloaded. Contexts preserved.')


def remember_host_workspace(tree=None):
    tree = tree or host_tree()
    remember_session_focus(tree)
    focused = next((node for node in tree_nodes(tree) if node.get('focused')), {})
    if nested_window(focused.get('window_properties', {})):
        return
    registered = {ctx['workspace'] for ctx in contexts(os.getuid())}
    current = next((ws for ws in host_workspaces() if ws['focused'] and ws['num'] not in registered), None)
    if not current:
        return
    path = runtime() / 'host-workspace.txt'
    if not path.exists() or path.read_text() != current['name']:
        write(path, current['name'], 0o600)


def remember_session_focus(tree):
    focused = next((node for node in tree_nodes(tree) if node.get('focused')), {})
    props = focused.get('window_properties', {})
    if props.get('class', '').lower() == 'rofi':
        return
    ids = {f'in3-{ctx["id"]}': ctx['id'] for ctx in contexts(os.getuid())}
    current = ids.get(props.get('instance'), 'host')
    path = runtime() / 'session-history.json'
    try:
        history = json.loads(path.read_text())
    except (OSError, ValueError):
        history = []
    history = [item for item in history if isinstance(item, str) and item in {'host', *ids.values()}]
    updated = [current] + [item for item in history if item != current]
    if updated != history:
        write(path, json.dumps(updated), 0o600)


class SuperState:
    """Read modifier state without grabbing or modifying the user's keyboard."""
    def __init__(self):
        library = ctypes.util.find_library('X11')
        if not library:
            fail('Missing libX11 for session switcher.')
        self.x11 = ctypes.CDLL(library)
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ubyte)]
        self.display = self.x11.XOpenDisplay(None)
        if not self.display:
            fail('Could not connect to the host X11 display.')
        self.codes = [self.x11.XKeysymToKeycode(self.display, key) for key in (0xffeb, 0xffec)]

    def down(self):
        keys = (ctypes.c_ubyte * 32)()
        self.x11.XQueryKeymap(self.display, keys)
        return any(code and keys[code // 8] & (1 << (code % 8)) for code in self.codes)

    def close(self):
        self.x11.XCloseDisplay(self.display)


def release_switch_popup(pid):
    # Ask rofi for its selected row with a custom exit code, distinct from Enter.
    # XSendEvent targets only our popup, never the newly focused application.
    windows = subprocess.run(['xdotool', 'search', '--onlyvisible', '--pid', str(pid)],
                             capture_output=True, text=True, timeout=1)
    if windows.returncode or not windows.stdout.strip():
        return False
    window = windows.stdout.splitlines()[0]
    result = subprocess.run(['xdotool', 'key', '--window', window, 'F13'],
                            capture_output=True, text=True, timeout=1)
    return result.returncode == 0


def switch_popup(labels, selected, held=False, auto_accept=None):
    auto_accept = auto_accept if auto_accept is not None else [True] * len(labels)
    keyboard = SuperState() if held else None
    process = None
    try:
        # A quick tap can release Super before the process is even scheduled.
        if keyboard and not keyboard.down():
            if auto_accept[selected]:
                return selected
            keyboard.close()
            keyboard = None
        command = ['rofi', '-dmenu', '-no-custom', '-format', 'i', '-p', 'Sessions',
                   '-selected-row', str(selected), '-no-sort', '-cycle',
                   '-pid', str(runtime() / 'switch-rofi.pid'),
                   '-kb-row-down', 'Super+Tab,Tab,Down',
                   '-kb-row-up', 'Super+ISO_Left_Tab,Super+Shift+Tab,ISO_Left_Tab,Up',
                   '-kb-element-next', '', '-kb-element-prev', '',
                   '-kb-accept-entry', 'Return,KP_Enter,Shift+Return,Control+Return',
                    '-kb-accept-alt', '', '-kb-accept-custom', '', '-kb-accept-custom-alt', '',
                    '-kb-custom-1', 'F13' if keyboard else '',
                    '-kb-cancel', 'Escape,Super+Escape,Super+Shift+Escape,Control+g',
                    '-mesg', 'Tab: next · Shift+Tab: previous · Release Super: switch to open session · '
                    'Enter: switch / start · Esc: cancel' if keyboard else
                    'Tab: next · Shift+Tab: previous · Enter: switch / start · Esc: cancel']
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        process.stdin.write('\n'.join(labels))
        process.stdin.close()
        process.stdin = None
        released_at = None
        while process.poll() is None:
            if keyboard and not keyboard.down():
                released_at = released_at or time.monotonic()
                release_switch_popup(process.pid)
                if time.monotonic() - released_at > 3:
                    fail('Could not close switcher on Super release.')
            time.sleep(.03)
        output, errors = process.communicate()
        if process.returncode == 1:
            raise Cancelled()
        if process.returncode not in (0, 10):
            fail('Could not open switcher: ' + errors.strip())
        index = int(output.strip())
        if not 0 <= index < len(labels):
            fail('Invalid session selection.')
        if process.returncode == 10 and not auto_accept[index]:
            # Preserve the highlighted inactive session, but require explicit
            # confirmation rather than starting it on modifier release.
            return switch_popup(labels, index, auto_accept=auto_accept)
        return index
    finally:
        if process and process.poll() is None:
            process.terminate()
            process.communicate(timeout=5)
        if keyboard:
            keyboard.close()


def switch_sessions(args):
    try:
        directory = runtime()
        with (directory / 'switch.lock').open('a') as lockfile:
            try:
                fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return  # The open popup handles further Tab presses itself.
            remember_host_workspace()
            registered = sorted(contexts(os.getuid()), key=lambda ctx: (ctx['workspace'], ctx['id']))
            if not registered:
                return
            labels = ['HOST · open']
            auto_accept = [True]
            for ctx in registered:
                alive = xephyr_alive(directory / ctx['id'])
                inner = service_active(os.getuid(), ctx['id'])
                state = ('open' if alive and inner else 'partial (restart)' if alive or inner
                         else 'closed (start)')
                labels.append(f'{ctx["name"]} · {state}')
                auto_accept.append(alive and inner)
            focused = next((node for node in tree_nodes(host_tree()) if node.get('focused')), {})
            instance = focused.get('window_properties', {}).get('instance')
            targets = [None] + registered
            current = next((i for i, ctx in enumerate(targets) if ctx and instance == f'in3-{ctx["id"]}'), 0)
            try:
                history = json.loads((directory / 'session-history.json').read_text())
            except (OSError, ValueError):
                history = []
            keys = ['host' if ctx is None else ctx['id'] for ctx in targets]
            order = [current]
            order += [keys.index(key) for key in history if key in keys and keys.index(key) not in order]
            order += [i for i in range(len(targets)) if i not in order]
            # Stable grouping keeps MRU order within open and inactive sessions.
            order.sort(key=lambda i: not auto_accept[i])
            targets = [targets[i] for i in order]
            labels = [labels[i] for i in order]
            auto_accept = [auto_accept[i] for i in order]
            current = order.index(current)
            selected = (current + (-1 if args.reverse else 1)) % len(targets)
            index = switch_popup(labels, selected, held=args.held, auto_accept=auto_accept)
            if targets[index] is None:
                path = directory / 'host-workspace.txt'
                name = path.read_text() if path.exists() else '0: HOST'
                if name not in {ws['name'] for ws in host_workspaces()}:
                    name = '0: HOST'
                i3_message('workspace --no-auto-back-and-forth ' + quoted(name))
                i3_message('mode "default"')
            else:
                start(SimpleNamespace(context=targets[index]['id']))
    except Cancelled:
        return
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        save_menu_error(error)
        message(str(error))


class ClipboardBridge:
    """Mirror CLIPBOARD between authenticated displays, without X access grants."""
    def __init__(self):
        self.seen = {}
        self.owners = {}
        self.value = None
        self.last_poll = 0

    def environments(self):
        envs = {'host': os.environ.copy()}
        for ctx in contexts(os.getuid()):
            directory = runtime() / ctx['id']
            if ctx.get('clipboard', True) and xephyr_alive(directory):
                auth = directory / 'Xauthority'
                if auth.exists():
                    envs[ctx['id']] = dict(os.environ, DISPLAY=f':{ctx["display"]}', XAUTHORITY=str(auth))
        return envs

    @staticmethod
    def read(env):
        def fetch(target):
            return subprocess.run(['xclip', '-selection', 'clipboard', '-out', '-target', target],
                                  env=env, capture_output=True, timeout=.4)
        try:
            targets = fetch('TARGETS')
            if targets.returncode:
                return None
            offered = targets.stdout.splitlines()
            target = next((name for name in ('image/png', 'UTF8_STRING', 'STRING')
                           if name.encode() in offered), None)
            if target is None:
                return None
            result = fetch(target)
            if result.returncode == 0:
                return target, result.stdout
        except (OSError, subprocess.TimeoutExpired):
            pass
        return None

    def publish(self, key, env, value):
        old = self.owners.pop(key, None)
        if old is not None:
            self.stop_owner(old)
        target, data = value
        process = subprocess.Popen(['xclip', '-selection', 'clipboard', '-in', '-target', target, '-quiet'],
                                   env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # A pipe writer runs concurrently: large images cannot block the observer.
        def supply():
            try:
                process.stdin.write(data)
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        threading.Thread(target=supply, daemon=True).start()
        self.owners[key] = process

    @staticmethod
    def stop_owner(process):
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def sync(self):
        if time.monotonic() - self.last_poll < .5:
            return
        self.last_poll = time.monotonic()
        envs = self.environments()
        for key in set(self.seen) - set(envs):
            self.seen.pop(key, None)
            owner = self.owners.pop(key, None)
            if owner is not None:
                self.stop_owner(owner)
        observed = {key: self.read(env) for key, env in envs.items()}
        for key, value in observed.items():
            if value is not None and ((key in self.seen and value != self.seen[key]) or
                                      (self.value is None and key == 'host')):
                self.value = value
        for key, env in envs.items():
            value = observed[key]
            if self.value is not None and value != self.value:
                self.publish(key, env, self.value)
                value = self.value
            self.seen[key] = value

    def close(self):
        for owner in self.owners.values():
            self.stop_owner(owner)
        self.owners.clear()


def watch_host(args):
    directory = runtime()
    with (directory / 'watch.lock').open('a') as lockfile:
        try:
            fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        sizes = {}
        clipboard = ClipboardBridge()
        with (directory / 'watch.log').open('a') as log:
            os.chmod(directory / 'watch.log', 0o600)
            process = subprocess.Popen(['i3-msg', '-m', '-t', 'subscribe',
                                        '["window","workspace","mode","output"]'],
                                       stdout=subprocess.PIPE, stderr=log, text=True)
            def terminate(*unused):
                raise SystemExit(0)
            previous_handler = signal.signal(signal.SIGTERM, terminate)
            try:
                while process.poll() is None:
                    try:
                        tree = host_tree()
                        remember_host_workspace(tree)
                        sync_host_mode(tree)
                        clipboard.sync()
                        registered = {f'in3-{c["id"]}': c for c in contexts(os.getuid())}
                        for node in tree_nodes(tree):
                            props = node.get('window_properties', {})
                            ctx = registered.get(props.get('instance')) if nested_window(props) else None
                            if not ctx:
                                continue
                            rect = node.get('window_rect', {})
                            rate = display_refresh(ctx, directory / ctx['id']) if ctx.get('backend') == 'weston' else None
                            size = (node.get('window'), rect.get('width'), rect.get('height'), rate,
                                    node.get('focused'), rect.get('x'), rect.get('y'))
                            if sizes.get(ctx['id']) != size and sync_context_monitor(ctx, node):
                                sync_context_pointer(ctx, node)
                                sizes[ctx['id']] = size
                    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
                        log.write(str(error) + '\n')
                        log.flush()
                    ready, _, _ = select.select([process.stdout], [], [], .5)
                    if ready and not process.stdout.readline():
                        break
            finally:
                clipboard.close()
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=5)
                signal.signal(signal.SIGTERM, previous_handler)


def helper(action, name, cookie=None):
    run(['sudo', '-n', HELPER, action, name], input=(cookie + '\n') if cookie else None,
        text=True)


def stop_locked(ctx, directory):
    # Kill the whole inner service first (including terminal/background processes).
    helper('stop', ctx['id'])
    if xephyr_alive(directory):
        state = json.loads((directory / 'xephyr.json').read_text())
        os.kill(state['pid'], 15)
        for _ in range(50):
            if not xephyr_alive(directory):
                break
            time.sleep(.1)
        if xephyr_alive(directory):
            # A stuck GPU supervisor may still have host-owned children. Its
            # private process group was created by launch_display.
            if state.get('backend') == 'weston':
                os.killpg(state['pid'], 9)
            else:
                os.kill(state['pid'], 9)
    (directory / 'xephyr.json').unlink(missing_ok=True)
    (directory / 'Xauthority').unlink(missing_ok=True)


def wait_for_probe(command, env, alive, terminated_message, timeout=30, ready_output=None):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        if not alive():
            fail(terminated_message)
        try:
            probe = subprocess.run(command, env=env,
                                   stdout=subprocess.PIPE if ready_output else subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, text=True, timeout=min(2, remaining))
        except subprocess.TimeoutExpired:
            # A handshake can stall briefly while the X server/WM initializes.
            pass
        else:
            if probe.returncode == 0 and (not ready_output or ready_output(probe.stdout)):
                return True
        time.sleep(.1)


def wm_present(output):
    match = re.search(r'window id # 0x([0-9a-fA-F]+)', output)
    return bool(match and int(match.group(1), 16) != 0)


def gpu_server(args):
    """Host-owned supervisor for a private Weston + rootful Xwayland pair."""
    if os.geteuid() == 0:
        fail('Run the GPU backend as the host user.')
    ctx = context_for(os.getuid(), args.context)
    if ctx.get('backend') != 'weston':
        fail('Context does not use the GPU backend.')
    validate(dict(ctx, geometry=args.geometry))
    refresh = getattr(args, 'refresh_mhz', 60000)
    if type(refresh) is not int or not 10000 <= refresh <= 600000:
        fail('Invalid GPU refresh clock.')
    module = refresh_module()
    shell = root_shell_module()
    pointer_module = pointer_capture_module()
    width, height = args.geometry.split('x')
    directory = runtime() / ctx['id']
    wayland_dir = directory / 'wayland'
    wayland_dir.mkdir(mode=0o700, exist_ok=True)
    # Private directory already identifies the context. Keep the socket name
    # short enough for sockaddr_un even with a maximum-length context ID.
    socket_name = f'wayland-{os.getpid()}'
    env = os.environ.copy()
    for key in ('WAYLAND_DISPLAY', 'WAYLAND_SOCKET', 'I3SOCK', 'SWAYSOCK', *gpu_environment(ctx)):
        env.pop(key, None)
    # Neither the nested user's runtime nor host X credentials reach inner apps.
    compositor_env = dict(env, XDG_RUNTIME_DIR=str(wayland_dir), IN3_REFRESH_MHZ=str(refresh))
    # Rootful Xwayland can retain its Wayland lock after an X11 game exits.
    # The adapter also checks the actual private X11 grab before capturing.
    pointer_grab_file = directory / 'pointer-grab-state'
    write(pointer_grab_file, '', 0o600)
    # Live sensitivity: "motion wheel". Weston's nested X11 path uses integer
    # coordinates and a small fixed wheel step, so it can feel slower than a
    # native desktop. Editing this private file adjusts both without a restart.
    pointer_gain_file = directory / 'pointer-gain'
    if not pointer_gain_file.exists():
        write(pointer_gain_file, '1.4 2\n', 0o600)
    pointer_env = dict(IN3_POINTER_GRAB_FILE=str(pointer_grab_file),
                       IN3_POINTER_GAIN_FILE=str(pointer_gain_file))
    if module:
        request = directory / 'refresh-mhz'
        applied = directory / 'refresh-applied'
        write(request, str(refresh) + '\n', 0o600)
        write(applied, '', 0o600)
        compositor_env.update(IN3_REFRESH_FILE=str(request), IN3_REFRESH_APPLIED=str(applied))
        render = directory / 'render-state'
        render_applied = directory / 'render-applied'
        write(render, '1\n', 0o600)
        write(render_applied, '1\n', 0o600)
        compositor_env.update(IN3_RENDER_FILE=str(render), IN3_RENDER_APPLIED=str(render_applied))
    else:
        (directory / 'refresh-mhz').unlink(missing_ok=True)
        (directory / 'refresh-applied').unlink(missing_ok=True)
        (directory / 'render-state').unlink(missing_ok=True)
        (directory / 'render-applied').unlink(missing_ok=True)
    # No second desktop panel, lock screen or XWM: i3 owns the rootful X display.
    compositor_config = directory / 'weston.ini'
    write(compositor_config, '[core]\nxwayland=false\nrepaint-window=1\n[shell]\npanel-position=none\n'
          'locking=false\nbackground-color=0xff000000\n', 0o600)
    processes = []
    def terminate(*unused):
        raise SystemExit(0)
    previous = {sig: signal.signal(sig, terminate) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        with (directory / 'weston.stdout.log').open('w') as weston_output, \
                (directory / 'xwayland.log').open('w') as xwayland_output:
            weston_log = directory / 'weston.log'
            # Weston appends to --log. A previous startup's XID must never be
            # mistaken for the new compositor window when restarting a context.
            write(weston_log, '', 0o600)
            command = [
                'weston', '--backend=x11', '--renderer=gl', f'--config={compositor_config}',
                f'--shell={str(shell).removesuffix("-shell.so")}', '--fullscreen',
                f'--socket={socket_name}', f'--width={width}', f'--height={height}',
                '--idle-time=0', f'--log={weston_log}']
            command += ['--modules=' + ','.join(str(path) for path in (module, pointer_module) if path)]
            weston = subprocess.Popen(command,
                # Interposition must start before loading the X11 backend, and
                # must never reach Xwayland or the nested user's applications.
                env=dict(compositor_env, LD_PRELOAD=str(pointer_module), **pointer_env),
                stdout=weston_output, stderr=weston_output)
            processes.append(weston)
            deadline = time.monotonic() + 20
            while True:
                if weston.poll() is not None or time.monotonic() > deadline:
                    fail(f'Weston failed to start. Check {weston_log}.')
                text = weston_log.read_text() if weston_log.exists() else ''
                window = re.search(r'x11 output \d+x\d+, window id (\d+)', text)
                rate_ready = module is None or 'in3 refresh:' in text
                if window and rate_ready and (wayland_dir / socket_name).exists():
                    break
                time.sleep(.1)
            # Weston hardcodes WM_CLASS. Identify only the XID emitted by this
            # process, never all Weston windows or another context's window.
            run(['xdotool', 'set_window', '--class', 'In3GPU', '--classname', f'in3-{ctx["id"]}',
                  '--name', f'in3g — {ctx["name"]} (GPU)', window[1]], env=env)
            # Fullscreen mapping can override the requested initial size.
            # Start the rootful surface at the compositor's actual dimensions,
            # before it receives pointer input or the inner i3 starts.
            output_size = re.search(r'x11 output (\d+)x(\d+), window id', text)
            root_geometry = f'{output_size[1]}x{output_size[2]}' if output_size else args.geometry
            xwayland = subprocess.Popen([
                'Xwayland', f':{ctx["display"]}', '-auth', str(directory / 'Xauthority'),
                '-nolisten', 'tcp', '-noreset', '-geometry', root_geometry, '-fullscreen',
                '-fakescreenfps', str(round(refresh / 1000))],
                env=dict(compositor_env, WAYLAND_DISPLAY=socket_name),
                stdout=xwayland_output, stderr=xwayland_output)
            processes.append(xwayland)
            pointer_probe = subprocess.Popen([RESOURCES / 'pointer-grab', pointer_grab_file],
                env=dict(env, DISPLAY=f':{ctx["display"]}',
                         XAUTHORITY=str(directory / 'Xauthority')),
                stdout=weston_output, stderr=weston_output)
            processes.append(pointer_probe)
            inner_started = False
            next_refresh = time.monotonic() + .5
            while weston.poll() is None and xwayland.poll() is None:
                if pointer_probe.poll() is not None:
                    fail('GPU pointer capture watcher exited unexpectedly.')
                active = service_active(os.getuid(), ctx['id'])
                if inner_started and not active:
                    break
                inner_started |= active
                if module and time.monotonic() >= next_refresh:
                    try:
                        sync_gpu_refresh(ctx, directory)
                    except (ValueError, OSError, subprocess.SubprocessError) as error:
                        print('Could not synchronize refresh rate: ' + str(error), file=sys.stderr)
                    next_refresh = time.monotonic() + .5
                time.sleep(.5)
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        # Close the whole inner cgroup/audio bridge if the window/backend dies.
        try:
            helper('stop', ctx['id'])
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            print('Could not close inner session: ' + str(error), file=sys.stderr)


def launch_display(ctx, geometry, env, auth, directory):
    refresh = None
    if ctx.get('backend') == 'weston':
        for executable in ('weston', 'Xwayland', 'xdotool', 'glxinfo'):
            if not shutil.which(executable):
                fail(f'Missing {executable}. Run install to set up the GPU backend.')
        refresh = initial_refresh(ctx)
        refresh_module()
        root_shell_module()
        command = ['/usr/bin/python3', '-I', str(Path(__file__).resolve()),
                   '_gpu-server', ctx['id'], '--geometry', geometry,
                   '--refresh-mhz', str(refresh)]
        logfile = directory / 'gpu.log'
    else:
        command = ['Xephyr', f':{ctx["display"]}', '-auth', str(auth), '-nolisten', 'tcp', '-noreset',
                   '-screen', geometry, '-glamor', '-resizeable', '-host-cursor',
                   '-no-host-grab', '-name', f'in3-{ctx["id"]}',
                   '-title', f'in3g — {ctx["name"]}']
        logfile = directory / 'xephyr.log'
    with logfile.open('w') as log:
        process = subprocess.Popen(command, env=env, stdout=log, stderr=log, start_new_session=True)
    write(directory / 'xephyr.json', json.dumps(dict(pid=process.pid,
          starttime=proc_identity(process.pid), backend=ctx.get('backend', 'xephyr'),
          refresh_mhz=refresh)), 0o600)
    return process, logfile


def start(args):
    if os.geteuid() == 0:
        fail('Run start as the host user without sudo.')
    if not os.environ.get('DISPLAY') or os.environ.get('XDG_SESSION_TYPE') == 'wayland':
        fail('An i3 session on X11 with DISPLAY set is required.')
    ctx = context_for(os.getuid(), args.context)
    background = getattr(args, 'background', False)
    previous_focus = next((node.get('id') for node in tree_nodes(host_tree())
                           if node.get('focused')), None) if background else None
    remember_host_workspace()
    directory = runtime() / ctx['id']
    directory.mkdir(mode=0o700, exist_ok=True)
    with lock(directory):
        if xephyr_alive(directory) and service_active(os.getuid(), ctx['id']):
            if not background:
                attach_context(ctx)
            return
        stop_locked(ctx, directory)
        display = f':{ctx["display"]}'
        if Path(f'/tmp/.X{ctx["display"]}-lock').exists() or Path(f'/tmp/.X11-unix/X{ctx["display"]}').exists():
            fail(f'Display {display} is busy. Choose another with add --update.')
        cookie = secrets.token_hex(16)
        auth = directory / 'Xauthority'
        write(auth, '', 0o600)
        run(['xauth', '-q', '-f', auth], input=f'add {display} . {cookie}\n', text=True)
        env = os.environ.copy()  # Xephyr needs HOST credentials, never nested credentials.
        nested_env = dict(env, DISPLAY=display, XAUTHORITY=str(auth))
        # i3-msg otherwise prefers the host's inherited socket over DISPLAY.
        nested_env.pop('I3SOCK', None)
        nested_env.pop('SWAYSOCK', None)
        if not background:
            context_workspace(ctx)
        geometry = initial_geometry(ctx, background=background)
        process, logfile = launch_display(ctx, geometry, env, auth, directory)
        try:
            ready = wait_for_probe(['xdpyinfo'], nested_env, lambda: process.poll() is None,
                                   f'Graphics backend exited. Check {logfile}.')
            if not ready:
                fail(f'Display {display} did not respond within 30 seconds. Check {logfile}.')
            helper('start', ctx['id'], cookie)
            # Query the nested X server, not the other UID's private i3 IPC socket.
            ready = wait_for_probe(['xprop', '-root', '_NET_SUPPORTING_WM_CHECK'], nested_env,
                                   lambda: process.poll() is None and service_active(os.getuid(), ctx['id']),
                                   'Inner session exited. Check in3 logs ' + ctx['id'],
                                   ready_output=wm_present)
            if not ready:
                fail('Inner i3 did not respond. Check in3 logs ' + ctx['id'])
            attach_context(ctx, background=background)
            if previous_focus is not None:
                i3_message(f'[con_id={previous_focus}] focus')
        except Exception:
            try:
                stop_locked(ctx, directory)
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
            raise


def stop(args):
    ctx = context_for(os.getuid(), args.context)
    directory = runtime() / ctx['id']
    directory.mkdir(mode=0o700, exist_ok=True)
    with lock(directory):
        stop_locked(ctx, directory)
    print(f'{ctx["id"]}: session closed.')


def status(args):
    print(f'{"CONTEXT":<20} {"USER":<24} {"DISPLAY":<8} {"WS":<6} {"BACKEND/GPU/HZ":<24} STATE')
    for ctx in contexts(os.getuid()):
        alive = xephyr_alive(runtime() / ctx['id'])
        inner = service_active(os.getuid(), ctx['id'])
        state = 'running' if alive and inner else 'partial' if alive or inner else 'stopped'
        graphics = ctx.get('backend', 'xephyr')
        if graphics == 'weston':
            graphics += '/' + ctx.get('gpu', 'auto')
            graphics += f'/{display_refresh(ctx, runtime() / ctx["id"]) / 1000:g}Hz' if alive else ''
        print(f'{ctx["id"]:<20} {ctx["user"]:<24} :{ctx["display"]:<7} {ctx["workspace"]:<6} '
              f'{graphics:<24} {state}')


def fps(args):
    ctx = context_for(os.getuid(), args.context)
    if ctx.get('backend') != 'weston':
        fail('Present measurements require the GPU backend.')
    seconds = getattr(args, 'seconds', 10)
    if not 1 <= seconds <= 60:
        fail('Use a duration between 1 and 60 seconds.')
    tool = RESOURCES / 'present-rate'
    if not tool.is_file():
        fail('Missing Present meter. Run ./install.sh.')
    window = next((node.get('window') for node in tree_nodes(host_tree())
                   if nested_window(node.get('window_properties', {})) and
                   node.get('window_properties', {}).get('instance') == f'in3-{ctx["id"]}'), None)
    if not window:
        fail('GPU context has no open window.')
    print(f'Measuring {ctx["name"]} for {seconds}s. Keep the context visible and animated; '
          'an idle desktop does not redraw continuously.', flush=True)
    result = run([tool, str(window), str(seconds)], capture_output=True, text=True, timeout=seconds + 5)
    values = json.loads(result.stdout)
    print(f'Presentations: {values["present_fps"]:.2f}/s; host clock: {values["host_hz"]:.2f} Hz; '
          f'refreshes per frame: {values["msc_per_frame"]:.3f}; skipped: {values["skipped"]}.')
    print('Measures compositor submissions to Xorg, not in-game FPS.')


def dialog(label, choices=None, default='', password=False, help_text='', selected=0):
    command = ['rofi', '-dmenu', '-p', label,
               '-kb-cancel', 'Escape,Control+g,Super+Escape,Control+Super+Escape']
    if help_text:
        command += ['-mesg', html.escape(help_text)]
    if choices is not None:
        # -only-match also forbids cancelling. -no-custom restricts entries
        # while still allowing Escape to leave without choosing anything.
        command += ['-no-custom', '-format', 'i', '-selected-row', str(selected)]
    else:
        command += ['-filter', default]
    if password:
        command += ['-password']
    result = subprocess.run(command, input='\n'.join(choices or []),
                            text=True, capture_output=True)
    if result.returncode == 1:
        raise Cancelled()
    if result.returncode:
        fail('Could not open rofi: ' + result.stderr.strip())
    if choices is not None:
        try:
            return int(result.stdout.strip())
        except ValueError:
            raise Cancelled() from None
    return result.stdout.rstrip('\n')


def message(text):
    result = subprocess.run(['rofi', '-e', text, '-kb-cancel', 'Escape,Control+g,Super+Escape'],
                            capture_output=True, text=True)
    if result.returncode not in (0, 1):
        fail('Could not display message: ' + result.stderr.strip())


def error_log_path():
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / '.local/state/in3ception/last-error.log'


def save_menu_error(error):
    path = error_log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(0o700)
        # No request payload is logged, especially not Unix passwords.
        write(path, time.strftime('%Y-%m-%d %H:%M:%S') + '\n' + str(error) + '\n', 0o600)
    except OSError:
        return None
    return path


def admin_request(payload):
    result = subprocess.run(['pkexec', '--disable-internal-agent', COMMAND, '_admin'],
                            input=json.dumps(payload), text=True, capture_output=True)
    if result.returncode == 126:  # Authentication dialog dismissed.
        raise Cancelled()
    if result.returncode:
        fail(result.stderr.strip() or 'Administrative authorization failed.')
    return result.stdout.strip()


def unix_password():
    password = dialog('New Unix password', password=True, help_text=FIELD_HELP['password'])
    if not password:
        fail('Password cannot be empty.')
    if password != dialog('Repeat Unix password', password=True,
                          help_text='Enter the same Linux password again. Input is hidden.'):
        fail('Passwords do not match.')
    return password


def graph_form(old=None):
    existing = contexts(os.getuid())
    if old:
        ctx = old.copy()
    else:
        name = identifier(dialog('New context ID', default='test',
                                 help_text=FIELD_HELP['id']).strip())
        ctx = dict(id=name, name=name.upper(), user=f'ctx-{name}',
                   display=next(n for n in range(100, 60000) if n not in {c['display'] for c in existing}),
                   workspace=next(n for n in range(89, 10000) if n not in {c['workspace'] for c in existing}),
                    geometry='auto', color='#285577', key=next_context_key(existing), browser='none', autostart=False)
    ctx.setdefault('git_name', '')
    ctx.setdefault('git_email', '')
    ctx.setdefault('clipboard', bool(old))
    ctx.setdefault('linger', False)
    ctx.setdefault('backend', 'xephyr' if old else DEFAULT_BACKEND)
    ctx.setdefault('gpu', 'auto')
    ctx.setdefault('refresh', 'auto')
    ctx.setdefault('wallpaper', '')
    flags = dict(use_existing_user=False, reset_i3=not bool(old))
    labels = dict(name='Display name', user='Unix user', geometry='Resolution',
                  color='Color', wallpaper='Wallpaper', key='Ctrl+Super shortcut', browser='Startup browser',
                   autostart='Preload at login', clipboard='Share clipboard', display='Display', workspace='Host workspace',
                  git_name='Git name', git_email='Git email',
                   backend='Graphics backend', gpu='Application GPU', refresh='GPU refresh rate (Hz)',
                   linger='Linger (services after logout)')
    if old:
        labels.pop('user')
    if UBUNTU:
        for field in ('backend', 'gpu', 'refresh'):
            labels.pop(field)
    fields = list(labels)
    while True:
        rows = ['Save'] + [f'{labels[f]}: {ctx[f] if ctx[f] != "" else "(none)"}' for f in fields]
        rows += [f'Rebuild i3 and utilities from template: {"yes" if flags["reset_i3"] else "no"}']
        if not old:
            rows += [f'Use existing account: {"yes" if flags["use_existing_user"] else "no"}']
        rows += ['Cancel']
        index = dialog(f'Configure {ctx["id"]}', rows,
                       help_text='Select a setting to edit it and view help. '
                       'Changes take effect when you select Save. '
                       'Cancel discards edits. Super is the Windows key.')
        if index == 0:
            validate(ctx)
            return dict(action='save', context=ctx, update=bool(old), **flags)
        if index == len(rows) - 1:
            raise Cancelled()
        if index == len(fields) + 1:
            flags['reset_i3'] = bool(dialog('Rebuild i3 and utilities', ['No', 'Yes'],
                                           selected=int(flags['reset_i3']), help_text=FIELD_HELP['reset_i3']))
            continue
        if index == len(fields) + 2 and not old:
            flags['use_existing_user'] = bool(dialog('Use existing account', ['No', 'Yes'],
                                                    selected=int(flags['use_existing_user']),
                                                    help_text=FIELD_HELP['use_existing_user']))
            continue
        field = fields[index - 1]
        if field == 'backend':
            values = ['xephyr', 'weston']
            ctx[field] = values[dialog(labels[field], ['Xephyr (classic)', 'GPU (Weston + Xwayland)'],
                                      selected=values.index(ctx[field]), help_text=FIELD_HELP[field])]
            if ctx[field] == 'xephyr':
                ctx['gpu'] = 'auto'
        elif field == 'gpu':
            values = ['auto', 'nvidia']
            ctx[field] = values[dialog(labels[field], ['Automatic', 'NVIDIA (PRIME offload)'],
                                      selected=values.index(ctx[field]), help_text=FIELD_HELP[field])]
            if ctx[field] == 'nvidia':
                ctx['backend'] = 'weston'
        elif field == 'browser':
            values = ['none', 'firefox', 'chromium', 'google-chrome-stable']
            ctx[field] = values[dialog(labels[field], values, selected=values.index(ctx[field]),
                                      help_text=FIELD_HELP[field])]
        elif field in ('autostart', 'clipboard', 'linger'):
            ctx[field] = bool(dialog(labels[field], ['No', 'Yes'], selected=int(ctx[field]),
                                     help_text=FIELD_HELP[field]))
        elif field == 'key':
            keys = [''] + list('234567890')
            ctx[field] = keys[dialog(labels[field], ['No shortcut'] + list('234567890'),
                                     selected=keys.index(ctx[field]), help_text=FIELD_HELP[field])]
        elif field == 'refresh':
            ctx[field] = parse_refresh(dialog(labels[field], default=str(ctx[field]),
                                              help_text=FIELD_HELP[field]))
        else:
            value = dialog(labels[field], default=str(ctx[field]), help_text=FIELD_HELP[field])
            ctx[field] = int(value) if field in ('display', 'workspace') else value


def reload_navigation():
    modes = run(['i3-msg', '-t', 'get_binding_modes'], capture_output=True, text=True)
    if SESSION_MODE in json.loads(modes.stdout):
        i3_message('reload')


def menu(args):
    try:
        choices = contexts(os.getuid())
        labels = []
        for ctx in choices:
            alive = xephyr_alive(runtime() / ctx['id'])
            inner = service_active(os.getuid(), ctx['id'])
            state = 'running' if alive and inner else 'partial' if alive or inner else 'stopped'
            labels.append(f'{ctx["name"]} · {ctx["user"]} · {state}')
        labels += ['Create user / context', 'Import host i3 config only', 'Diagnostics', 'Help',
                   'Last error', 'Host workspaces']
        selected = dialog('in3g', labels,
                          help_text='Select a context to open or manage it. Create adds a Linux identity. Super is the Windows key.')
        if selected == len(choices):
            admin_request(graph_form())
            reload_navigation()
            message('Context created. Open it from the in3g menu.')
            return
        if selected == len(choices) + 1:
            if dialog('Copy your i3 config for use by other users?', ['Cancel', 'Import i3 config'],
                      help_text='Review private paths, commands and credentials first. No additional files are copied.') != 1:
                return
            message(admin_request(dict(action='import')) +
                    '\nTo apply it, select Configure → Rebuild i3 and utilities.')
            return
        if selected == len(choices) + 2:
            result = subprocess.run([COMMAND, 'doctor'], capture_output=True, text=True)
            message(result.stdout + result.stderr)
            return
        if selected == len(choices) + 3:
            message(FIELD_HELP['id'] + '\n\nWith optional i3 integration: Ctrl+Super+Space opens settings. Super+Tab switches sessions. '
                     'Ctrl+Super+1 returns to HOST. Ctrl+Super+2–9 or 0 opens the assigned desktop. '
                     'Super+Escape also returns to the last HOST workspace. '
                    'Alt controls the nested desktop. Your host modifier is unchanged by default. '
                    'Switching keeps windows open. Closing the session ends its processes. '
                    'Select a setting to view help. '
                    'Creating users and saving settings require administrator authentication.')
            return
        if selected == len(choices) + 4:
            path = error_log_path()
            message(path.read_text() if path.exists() else 'No errors recorded by this version yet.')
            return
        if selected == len(choices) + 5:
            reserved = {c['workspace'] for c in choices}
            names = ['0: HOST'] + [w['name'] for w in host_workspaces()
                                  if w['num'] not in reserved and w['name'] != '0: HOST']
            index = dialog('Host workspaces', names,
                           help_text='Your previous workspaces are available here. '
                           'Super+Escape returns to HOST. Super+digit selects a host workspace.')
            i3_message('workspace --no-auto-back-and-forth ' + quoted(names[index]))
            i3_message('mode "default"')
            return
        ctx = choices[selected]
        action = dialog(ctx['name'], ['Configure', 'Close session', 'Set Unix password',
                                     'View logs', 'Enter / arrange desktop', 'Wallpaper'],
                        help_text='Configure edits settings. Enter moves the desktop to its workspace '
                        'in fullscreen while keeping windows open. '
                        'Super+f toggles fullscreen. '
                        'Stop the session before editing. Closing it ends its applications and processes. '
                        'Set Unix password enables login as this user. '
                        'View logs shows diagnostic information.')
        target = SimpleNamespace(context=ctx['id'])
        if action == 4:
            start(target)
        elif action == 0:
            if service_active(os.getuid(), ctx['id']):
                fail('Close this session from the menu before editing settings.')
            admin_request(graph_form(ctx))
            reload_navigation()
        elif action == 5:
            path = dialog('Wallpaper', default=ctx.get('wallpaper', ''),
                          help_text=FIELD_HELP['wallpaper']).strip()
            admin_request(dict(action='wallpaper', id=ctx['id'], path=path))
            message('Wallpaper updated. Applications remain open.')
        elif action == 1:
            stop(target)
        elif action == 2:
            admin_request(dict(action='password', id=ctx['id'], password=unix_password()))
            message('Unix password updated.')
        else:
            result = subprocess.run(['journalctl', '--no-pager', '-n', '80', '-u',
                                     unit_name(os.getuid(), ctx['id'])], capture_output=True, text=True)
            message(result.stdout + result.stderr)
    except Cancelled:
        return
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        path = save_menu_error(error)
        suffix = '\n\nYou can reopen this message from Last error.' if path else ''
        message(str(error) + suffix)


def graphical_admin(args):
    if os.geteuid() != 0 or not os.environ.get('PKEXEC_UID', '').isdigit():
        fail('Graphical administration requires pkexec authentication.')
    caller = pwd.getpwuid(int(os.environ['PKEXEC_UID']))
    host = root_host(SimpleNamespace(host_user=caller.pw_name))
    data = sys.stdin.read(65537)
    if len(data) > 65536:
        fail('Administrative request too large.')
    payload = json.loads(data)
    if not isinstance(payload, dict):
        fail('Invalid administrative request.')
    action = payload.get('action')
    if action == 'import':
        import_current_i3(host)
        return
    if action == 'wallpaper':
        change_wallpaper(host, context_for(host.pw_uid, payload['id']), payload['path'])
        return
    if action == 'password':
        ctx = context_for(host.pw_uid, payload['id'])
        password = payload['password']
        if not isinstance(password, str) or not password or any(c in password for c in '\n\r\x00'):
            fail('Invalid password.')
        run(['chpasswd'], input=f'{ctx["user"]}:{password}\n', text=True)
        return
    if action != 'save':
        fail('Unknown administrative operation.')
    ctx = validate(payload['context'])
    fields = ('name', 'user', 'display', 'workspace', 'geometry', 'color', 'key', 'browser',
              'autostart', 'clipboard', 'git_name', 'git_email', 'backend', 'gpu', 'refresh', 'wallpaper',
              'linger')
    options = {field: ctx.get(field) for field in fields}
    options.update(context=ctx['id'], host_user=host.pw_name, password=False, configure_i3=False)
    for flag in ('update', 'use_existing_user', 'reset_i3'):
        if type(payload.get(flag)) is not bool:
            fail('Invalid administrative option: ' + flag)
        options[flag] = payload[flag]
    add(SimpleNamespace(**options))


def doctor(args):
    missing = []
    for tool in ['Xephyr', 'i3', 'i3-msg', 'xauth', 'xdpyinfo', 'xprop', 'dbus-update-activation-environment',
                 'ssh-agent', 'systemd-run', 'rofi', 'pkexec', 'xrdb', 'setxkbmap', 'xrandr', 'setfacl',
                 'xdotool', *([] if UBUNTU else GPU_TOOLS)]:
        found = shutil.which(tool)
        print(f'{tool}: {found or "MISSING"}')
        if not found:
            missing.append(tool)
    print(f'Session: {os.environ.get("XDG_SESSION_TYPE", "unknown")}; DISPLAY={os.environ.get("DISPLAY", "") }')
    if shutil.which('getenforce'):
        run(['getenforce'])
    if not UBUNTU and shutil.which('weston'):
        module = refresh_module(required=False)
        print(f'Weston refresh module: {module or "MISSING or requires rebuild with ./install.sh"}')
        if not module:
            missing.append('compatible Weston refresh module')
        shell = root_shell_module(required=False)
        print(f'Weston rootful shell: {shell or "MISSING or requires rebuild with ./install.sh"}')
        if not shell:
            missing.append('compatible Weston rootful shell')
        pointer = pointer_capture_module(required=False)
        print(f'Weston relative pointer capture: {pointer or "MISSING or requires rebuild with ./install.sh"}')
        if not pointer:
            missing.append('compatible Weston capture adapter')
        if not (RESOURCES / 'pointer-grab').is_file():
            missing.append('X11 pointer watcher')
    print(f'Xorg Present meter: {RESOURCES / "present-rate"}')
    if not (RESOURCES / 'present-rate').is_file():
        missing.append('Xorg Present meter')
    for ctx in contexts(os.getuid()):
        for action in ('start', 'stop'):
            run(['sudo', '-n', '-l', HELPER, action, ctx['id']])
    if missing:
        fail('Missing dependencies: ' + ', '.join(missing))


def main():
    parser = argparse.ArgumentParser(description='in3g: nested i3 by Unix identity')
    sub = parser.add_subparsers(dest='command', required=True)
    install_parser = sub.add_parser('install', help='Install in3g with optional desktop integration (sudo)')
    install_parser.add_argument('--host-user')
    install_parser.add_argument('--skip-packages', action='store_true')
    desktop_arguments(install_parser)
    install_parser.set_defaults(function=install)
    add_parser = sub.add_parser('add', help='Create or edit a context (sudo); omit ID for interactive setup')
    add_parser.add_argument('context', nargs='?')
    add_parser.add_argument('--host-user')
    for field in ('name', 'user', 'geometry', 'color', 'git-name', 'git-email', 'wallpaper'):
        add_parser.add_argument('--' + field)
    add_parser.add_argument('--key', help='Ctrl+Super shortcut digit; leave blank to disable.')
    for field in ('display', 'workspace'):
        add_parser.add_argument('--' + field, type=int)
    add_parser.add_argument('--browser', choices=['none', 'firefox', 'chromium', 'google-chrome-stable'])
    add_parser.add_argument('--autostart', action=argparse.BooleanOptionalAction, default=None)
    add_parser.add_argument('--clipboard', action=argparse.BooleanOptionalAction, default=None)
    add_parser.add_argument('--linger', action=argparse.BooleanOptionalAction, default=None,
                            help='Keep user services running after logout (default: off).')
    add_parser.add_argument('--backend', choices=['xephyr', 'weston'],
                            help='Graphics: classic Xephyr or Weston + Xwayland for GPU.')
    add_parser.add_argument('--gpu', choices=['auto', 'nvidia'],
                            help='Application GPU; NVIDIA requires --backend weston.')
    add_parser.add_argument('--refresh', type=parse_refresh,
                            help='GPU refresh: auto (host monitor) or a rate in Hz, e.g. 240.')
    for field in ('update', 'use-existing-user', 'password', 'configure-i3', 'reset-i3'):
        add_parser.add_argument('--' + field, action='store_true')
    add_parser.set_defaults(function=add)
    for name, function in [('start', start), ('stop', stop), ('toggle', start)]:
        command = sub.add_parser(name)
        command.add_argument('context')
        if name in ('start', 'toggle'):
            command.add_argument('--background', action='store_true', help='Preload without changing focus')
        command.set_defaults(function=function)
    for name, function in [('status', status), ('menu', menu), ('doctor', doctor),
                           ('host', go_host), ('watch', watch_host)]:
        sub.add_parser(name).set_defaults(function=function)
    fps_parser = sub.add_parser('fps', help='Measure GPU context Xorg presentations from HOST')
    fps_parser.add_argument('context')
    fps_parser.add_argument('--seconds', type=int, default=10)
    fps_parser.set_defaults(function=fps)
    switch = sub.add_parser('switch', help='Switch sessions or start a stopped session')
    switch.add_argument('--held', action='store_true', help='Select on Super release (i3 binding)')
    switch.add_argument('--reverse', action='store_true')
    switch.set_defaults(function=switch_sessions)
    reset = sub.add_parser('reset', help='Recover host navigation without closing contexts (also from a TTY)')
    reset.add_argument('--host-user', help='Target host if the user belongs to multiple hosts')
    reset.set_defaults(function=reset_navigation)
    reset_root_parser = sub.add_parser('_reset-root', help=argparse.SUPPRESS)
    reset_root_parser.add_argument('uid', type=int)
    reset_root_parser.set_defaults(function=reset_root)
    sub.add_parser('_reset-host', help=argparse.SUPPRESS).set_defaults(function=reset_host)
    logs = sub.add_parser('logs')
    logs.add_argument('context')
    logs.set_defaults(function=lambda a: run(['journalctl', '-f', '-u',
                        unit_name(os.getuid(), context_for(os.getuid(), a.context)['id'])]))
    helper_parser = sub.add_parser('_session', help='Internal helper (via sudo)')
    helper_parser.add_argument('action', choices=['start', 'stop'])
    helper_parser.add_argument('context')
    helper_parser.set_defaults(function=session)
    gpu_parser = sub.add_parser('_gpu-server', help=argparse.SUPPRESS)
    gpu_parser.add_argument('context')
    gpu_parser.add_argument('--geometry', required=True)
    gpu_parser.add_argument('--refresh-mhz', type=int, default=60000)
    gpu_parser.set_defaults(function=gpu_server)
    audio = sub.add_parser('_audio', help='Internal audio bridge')
    audio.add_argument('upstream')
    audio.add_argument('socket')
    audio.set_defaults(function=audio_proxy)
    for name, function in [('_admin', graphical_admin), ('_assets', install_assets),
                           ('_host-defaults', install_host_defaults)]:
        sub.add_parser(name).set_defaults(function=function)
    snapshot_parser = sub.add_parser('_snapshot')
    snapshot_parser.add_argument('--import-assets')
    snapshot_parser.set_defaults(function=snapshot)
    image = sub.add_parser('_read-wallpaper', help=argparse.SUPPRESS)
    image.add_argument('path')
    image.set_defaults(function=read_wallpaper)
    sub.add_parser('_configure-flameshot', help=argparse.SUPPRESS).set_defaults(function=configure_flameshot)
    check = sub.add_parser('_check-i3')
    check.add_argument('config')
    check.set_defaults(function=lambda a: validate_i3_config(a.config))
    apply = sub.add_parser('_apply-host')
    apply.add_argument('config')
    apply.add_argument('backup')
    apply.add_argument('--options', action='store_true')
    apply.set_defaults(function=apply_host_config)
    args = parser.parse_args()
    try:
        args.function(args)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(f'in3: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
