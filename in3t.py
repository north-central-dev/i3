#!/usr/bin/python3 -I
"""in3 terminal workspace. The host owns tmux; each context owns its shells."""
import argparse
import curses
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import time

ETC = Path('/etc/in3ception')  # Keep existing registrations compatible.
HELPER = '/usr/local/libexec/in3/terminal'
SESSION = 'in3t'
UI_REVISION = '3'


def native_desktop(initial=None):
    if not shutil.which('nvim'):
        raise ValueError('Missing Neovim: reinstall in3t without --skip-packages')
    script = Path(__file__).resolve().parent / 'desktop/terminal.lua'
    if not script.is_file():
        script = Path('/usr/local/share/in3/terminal.lua')
    if not script.is_file():
        raise ValueError('Missing in3t interface. Run ./install.sh --components in3t')
    host = pwd.getpwuid(os.getuid())
    choices = [dict(id='HOST', name='HOST', user=host.pw_name), *registered(os.getuid())]
    if initial is not None and initial not in {ctx['id'] for ctx in choices}:
        raise ValueError('Context is not registered for this host')
    # The tmux launch command may be visible to other processes. Exclude
    # registry metadata such as Git addresses and private wallpaper paths.
    entries = [dict(id=ctx['id'], name=ctx['name'], user=ctx['user'],
                    command=shell_command(ctx['id'])) for ctx in choices]
    payload = json.dumps(dict(home=host.pw_dir, initial=initial or 'HOST', contexts=entries))
    command = shlex.join(['env', 'IN3_TUI=' + payload, 'nvim', '--clean', '-n', '-i', 'NONE',
                          '-u', 'NONE', '-c', 'lua dofile(' + json.dumps(str(script)) + ')'])
    session = 'in3t-ui'
    existing = not call('tmux', 'has-session', '-t', '=' + session, capture=True, check=False).returncode
    if not existing:
        call('tmux', 'new-session', '-d', '-s', session, '-n', 'in3t', command)
    else:
        call('tmux', 'send-keys', '-t', session, 'C-\\', 'C-n')
        reload_command = ':lua dofile(' + json.dumps(str(script)) + ')'
        if initial:
            reload_command += '; for _,ctx in ipairs(In3.contexts) do if ctx.id == ' + json.dumps(initial) + ' then In3.open(ctx) end end'
        call('tmux', 'send-keys', '-t', session, '-l',
             reload_command)
        call('tmux', 'send-keys', '-t', session, 'Enter')
    # Legacy tmux-only workspaces stay alive in the old in3t session.
    call('tmux', 'set-option', '-t', session, 'status', 'off')
    # One editor may have a physical console and SSH clients attached together.
    # Never crop its cursor/status line on the smaller terminal.
    call('tmux', 'set-option', '-t', session, 'window-size', 'smallest')
    call('tmux', 'set-option', '-t', session, 'key-table', 'in3t-native')
    call('tmux', 'bind-key', '-T', 'in3t-native', 'C-b', 'switch-client', '-T', 'in3t-native-prefix')
    call('tmux', 'bind-key', '-T', 'in3t-native', 'F10', 'detach-client')
    call('tmux', 'bind-key', '-T', 'in3t-native-prefix', 'd', 'detach-client')
    call('tmux', 'bind-key', '-T', 'in3t-native-prefix', 'C-b', 'send-keys', 'C-b')
    if os.environ.get('TMUX'):
        call('tmux', 'switch-client', '-t', '=' + session)
    else:
        os.execvp('tmux', ['tmux', 'attach-session', '-t', '=' + session])


def terminal_counts():
    result = {}
    output = call('tmux', 'list-panes', '-s', '-t', '=' + SESSION, '-F',
                  '#{@in3_context}|#{@in3_sidebar}|#{pane_dead}', capture=True).stdout
    for row in output.splitlines():
        context, sidebar, dead = row.split('|')
        if sidebar != '1' and dead != '1':
            result[context] = result.get(context, 0) + 1
    return result


def sidebar_rows(choices, selected, current, counts, height, width, help_open=False):
    """Plain console-friendly layout, independent of curses and terminal colours."""
    rows = [(0, ' in3t', 'title'), (1, ' Terminal desktops', 'muted'),
            (3, ' CONTEXTS', 'muted')]
    footer = [' Enter  open / resume', ' j/k    choose context', ' Esc    return to shell',
              ' Ctrl+w d  detach safely', ' ?      shortcut help']
    if help_open:
        guide = [' Ctrl+w, then:', '', ' c      contexts', ' h/j/k/l move focus',
                 ' v      split side by side', ' s      split top/bottom',
                 ' H/J/K/L resize pane', ' n/p    switch open context',
                 ' z      zoom pane', ' d      detach safely', '',
                 ' Processes keep running.', ' Ctrl+w Ctrl+w passes the', ' shortcut to the app.']
        rows += [(i + 5, text, 'normal') for i, text in enumerate(guide)]
        footer = [' ? / Esc  close help']
    else:
        stride = 3 if height >= 24 else 2
        visible = max(1, (height - len(footer) - 7) // stride)
        start = max(0, selected - visible + 1)
        for index in range(start, min(len(choices), start + visible)):
            ctx = choices[index]
            count = counts.get(ctx['id'], 0)
            state = f'{count} terminal' + ('s' if count != 1 else '') if count else 'not open'
            marker = '*' if ctx['id'] == current else ' '
            role = 'selected' if index == selected else 'normal'
            y = 5 + (index - start) * stride
            rows.append((y, f' {marker} {ctx["name"]}', role))
            rows.append((y + 1, f'   {ctx["user"]}', role if role == 'selected' else 'muted'))
            if stride == 3:
                rows.append((y + 2, f'   {state}', role if role == 'selected' else 'muted'))
        if start or start + visible < len(choices):
            rows.append((height - len(footer) - 2, f' {selected + 1}/{len(choices)} contexts', 'muted'))
    rows += [(height - len(footer) + i - 1, text, 'muted') for i, text in enumerate(footer)]
    return [(y, text[:max(0, width - 1)], role) for y, text, role in rows if 0 <= y < height - 1]


def call(*args, capture=False, check=True):
    return subprocess.run(list(args), check=check, text=True,
                          capture_output=capture)


def registered(uid):
    result = []
    for path in sorted((ETC / str(uid) / 'contexts').glob('*.json')):
        ctx = json.loads(path.read_text())
        if not re.fullmatch(r'[a-z][a-z0-9_-]*', ctx['id']):
            raise ValueError('Invalid context ID')
        result.append(ctx)
    return result


def shell_command(context):
    if context == 'HOST':
        return shlex.join([pwd.getpwuid(os.getuid()).pw_shell or '/bin/bash', '-l'])
    if context not in {ctx['id'] for ctx in registered(os.getuid())}:
        raise ValueError('Context is not registered for this host')
    return shlex.join(['sudo', '-n', HELPER, context])


def terminal(context):
    if os.geteuid() != 0 or not os.environ.get('SUDO_UID'):
        raise ValueError('This helper requires sudo')
    uid = int(os.environ['SUDO_UID'])
    ctx = next((c for c in registered(uid) if c['id'] == context), None)
    if not ctx:
        raise ValueError('Unauthorized context')
    user = pwd.getpwnam(ctx['user'])
    if user.pw_uid in (0, uid):
        raise ValueError('Context requires a separate identity')
    env = ['PATH=/usr/local/bin:/usr/bin:/bin', f'HOME={user.pw_dir}',
           f'USER={user.pw_name}', f'LOGNAME={user.pw_name}',
           f'SHELL={user.pw_shell}', f'TERM={os.environ.get("TERM", "xterm-256color")}',
           'LANG=C.UTF-8', f'IN3_CONTEXT={context}']
    runtime = Path('/run/user') / str(user.pw_uid)
    if runtime.is_dir() and runtime.stat().st_uid == user.pw_uid:
        env.extend([f'XDG_RUNTIME_DIR={runtime}', f'DBUS_SESSION_BUS_ADDRESS=unix:path={runtime}/bus'])
    os.chdir(user.pw_dir)
    os.execvp('runuser', ['runuser', '-u', user.pw_name, '--', 'env', '-i',
                          *env, user.pw_shell or '/bin/bash', '-l'])


def choose(screen, persistent=False):
    choices = [dict(id='HOST', name='HOST', user=pwd.getpwuid(os.getuid()).pw_name),
               *registered(os.getuid())]
    selected = 0
    current = 'HOST'
    if persistent:
        current = call('tmux', 'show-option', '-wv', '-t', os.environ['TMUX_PANE'],
                       '@in3_context', capture=True).stdout.strip()
        selected = next((i for i, ctx in enumerate(choices) if ctx['id'] == current), 0)
    try:
        curses.curs_set(0)
    except curses.error:
        pass  # Some Linux console terminal descriptions cannot hide the cursor.
    screen.keypad(True)
    screen.timeout(500 if persistent else -1)
    help_open = False
    counts = {}
    next_update = 0
    notice = ''
    while True:
        if persistent and time.monotonic() >= next_update:
            counts = terminal_counts()
            next_update = time.monotonic() + 2
        screen.erase()
        height, width = screen.getmaxyx()
        styles = {'title': curses.A_BOLD, 'muted': curses.A_DIM,
                  'normal': curses.A_NORMAL, 'selected': curses.A_REVERSE | curses.A_BOLD}
        for y, text, role in sidebar_rows(choices, selected, current, counts, height, width, help_open):
            if width > 1:
                screen.addnstr(y, 0, text.ljust(width - 1), width - 1, styles[role])
        if notice and height > 3 and width > 1:
            screen.addnstr(2, 0, notice, width - 1, curses.A_BOLD)
        screen.refresh()
        key = screen.getch()
        if key == ord('?'):
            help_open = not help_open
            continue
        if help_open:
            if key in (27, ord('q')):
                help_open = False
            continue
        if key in (ord('q'), 27):
            if persistent:
                focus_terminal(os.environ['TMUX_PANE'])
                continue
            return None
        if key in (curses.KEY_DOWN, ord('j')):
            selected = (selected + 1) % len(choices)
        elif key in (curses.KEY_UP, ord('k')):
            selected = (selected - 1) % len(choices)
        elif key in (10, 13, curses.KEY_ENTER):
            if persistent:
                try:
                    enter(choices[selected]['id'], attach=False)
                    notice = ''
                    next_update = 0
                except (ValueError, OSError, subprocess.SubprocessError) as error:
                    notice = str(error)
            else:
                return choices[selected]['id']


def panes(target):
    return [row.split() for row in call('tmux', 'list-panes', '-t', target, '-F',
                                      '#{pane_id} #{@in3_sidebar}', capture=True).stdout.splitlines()]


def focus_terminal(target):
    pane = next((row[0] for row in panes(target) if len(row) == 1 or row[1] != '1'), None)
    if pane:
        call('tmux', 'select-pane', '-t', pane)
    return pane


def ensure_sidebar(target):
    sidebar = next((row[0] for row in panes(target) if len(row) > 1 and row[1] == '1'), None)
    command = shlex.join(['/usr/bin/python3', '-I', str(Path(__file__).resolve()), '_sidebar'])
    if not sidebar:
        sidebar = call('tmux', 'split-window', '-t', target, '-b', '-h', '-f', '-l', '30',
                       '-d', '-P', '-F', '#{pane_id}', command, capture=True).stdout.strip()
        call('tmux', 'set-option', '-p', '-t', sidebar, '@in3_sidebar', '1')
        call('tmux', 'set-option', '-p', '-t', sidebar, '@in3_ui_revision', UI_REVISION)
    else:
        revision = call('tmux', 'show-option', '-pv', '-t', sidebar, '@in3_ui_revision',
                        capture=True, check=False).stdout.strip()
        if revision != UI_REVISION:
            # Refresh only the UI process, never any user terminal.
            call('tmux', 'respawn-pane', '-k', '-t', sidebar, command)
            call('tmux', 'resize-pane', '-t', sidebar, '-x', '30')
            call('tmux', 'set-option', '-p', '-t', sidebar, '@in3_ui_revision', UI_REVISION)
    call('tmux', 'set-option', '-w', '-t', target, '@in3_sidebar_pane', sidebar)
    call('tmux', 'set-option', '-w', '-t', target, 'pane-border-status', 'top')
    call('tmux', 'set-option', '-w', '-t', target, 'pane-border-format',
          ' #{?@in3_sidebar, ,#{@in3_context} / panel #{pane_index} / #{pane_current_command}} ')
    call('tmux', 'set-option', '-w', '-t', target, 'remain-on-exit', 'failed')
    call('tmux', 'set-option', '-w', '-t', target, 'pane-border-style', 'fg=white,dim')
    call('tmux', 'set-option', '-w', '-t', target, 'pane-active-border-style', 'fg=white')
    call('tmux', 'set-option', '-w', '-t', target, 'window-status-style', 'fg=white,bg=black,dim')
    call('tmux', 'set-option', '-w', '-t', target, 'window-status-current-style', 'fg=white,bg=black,bold')
    return sidebar


def ensure_session():
    if call('tmux', 'has-session', '-t', '=' + SESSION, capture=True, check=False).returncode:
        call('tmux', 'new-session', '-d', '-s', SESSION, '-n', 'HOST', shell_command('HOST'))
        call('tmux', 'set-option', '-w', '-t', SESSION + ':HOST', '@in3_context', 'HOST')
        call('tmux', 'set-option', '-w', '-t', SESSION + ':HOST', 'automatic-rename', 'off')
    # Session-local key table, leaving other tmux workspaces unchanged.
    call('tmux', 'set-option', '-t', SESSION, 'key-table', 'in3t')
    call('tmux', 'bind-key', '-T', 'in3t', 'C-b', 'switch-client', '-T', 'in3t-prefix')
    call('tmux', 'bind-key', '-T', 'in3t', 'C-w', 'switch-client', '-T', 'in3t-prefix')
    for key, args in {
        'c': ['run-shell', "tmux select-pane -t '#{@in3_sidebar_pane}'"],
        'v': ['run-shell', 'in3t split --horizontal'],
        's': ['run-shell', 'in3t split'],
        '|': ['run-shell', 'in3t split --horizontal'],
        '-': ['run-shell', 'in3t split'],
        'n': ['next-window'], 'p': ['previous-window'],
        'o': ['select-pane', '-t', ':.+'], 'z': ['resize-pane', '-Z'],
        'h': ['select-pane', '-L'], 'j': ['select-pane', '-D'],
        'k': ['select-pane', '-U'], 'l': ['select-pane', '-R'],
        'H': ['resize-pane', '-L', '5'], 'J': ['resize-pane', '-D', '5'],
        'K': ['resize-pane', '-U', '5'], 'L': ['resize-pane', '-R', '5'],
        'd': ['detach-client'], 'C-b': ['send-prefix'],
        'C-w': ['send-keys', 'C-w'],
    }.items():
        call('tmux', 'bind-key', '-T', 'in3t-prefix', key, *args)
    call('tmux', 'set-option', '-t', SESSION, 'status-left-length', '45')
    call('tmux', 'set-option', '-t', SESSION, 'status-left', ' in3t | ')
    call('tmux', 'set-option', '-t', SESSION, 'status-right', ' #{@in3_context} ')
    call('tmux', 'set-option', '-t', SESSION, 'status', '2')
    call('tmux', 'set-option', '-t', SESSION, 'status-format[1]',
         ' Ctrl+w: c contexts | v/s split | h/j/k/l focus | d detach safely ')
    call('tmux', 'set-option', '-t', SESSION, 'mouse', 'on')
    # Basic console colours work on TERM=linux as well as SSH terminals.
    # Avoid inheriting tmux's bright green default status bar.
    call('tmux', 'set-option', '-t', SESSION, 'status-style', 'fg=white,bg=black,dim')
    call('tmux', 'set-option', '-t', SESSION, 'message-style', 'fg=white,bg=black')
    call('tmux', 'set-option', '-t', SESSION, 'message-command-style', 'fg=white,bg=black')


def enter(context, attach=True):
    command = shell_command(context)
    ensure_session()
    windows = call('tmux', 'list-windows', '-t', '=' + SESSION, '-F',
                   '#{window_id} #{@in3_context}', capture=True).stdout.splitlines()
    target = next((row.split()[0] for row in windows if len(row.split()) > 1 and row.split()[1] == context), None)
    if target is None:
        target = call('tmux', 'new-window', '-d', '-P', '-F', '#{window_id}',
                      '-t', SESSION + ':', '-n', context, command, capture=True).stdout.strip()
        call('tmux', 'set-option', '-w', '-t', target, '@in3_context', context)
        call('tmux', 'set-option', '-w', '-t', target, 'automatic-rename', 'off')
    ensure_sidebar(target)
    if not focus_terminal(target):
        call('tmux', 'split-window', '-t', target, '-h', command)
    call('tmux', 'select-window', '-t', target)
    if not attach:
        return
    if not os.environ.get('TMUX'):
        os.execvp('tmux', ['tmux', 'attach-session', '-t', '=' + SESSION])
    else:
        call('tmux', 'switch-client', '-t', '=' + SESSION)


def split(horizontal):
    if not os.environ.get('TMUX'):
        raise ValueError('Open a pane from in3t')
    pane = os.environ.get('TMUX_PANE')
    if not pane:
        raise ValueError('Could not identify the in3t pane')
    session = call('tmux', 'display-message', '-p', '-t', pane, '#{session_name}', capture=True).stdout.strip()
    if session != SESSION:
        raise ValueError('Pane must belong to in3t')
    context = call('tmux', 'show-option', '-wv', '-t', pane, '@in3_context', capture=True).stdout.strip()
    sidebar = call('tmux', 'show-option', '-pv', '-t', pane, '@in3_sidebar', capture=True, check=False).stdout.strip()
    if sidebar == '1':
        pane = focus_terminal(pane)
        if not pane:
            raise ValueError('Press Enter to open a terminal first')
    call('tmux', 'split-window', '-t', pane, '-h' if horizontal else '-v', shell_command(context))


def main():
    parser = argparse.ArgumentParser(description='in3t — terminal desktops by Unix identity')
    parser.add_argument('action', nargs='?', default='desktop', choices=['desktop', 'select', 'enter', 'split', '_terminal', '_sidebar'])
    parser.add_argument('context', nargs='?')
    parser.add_argument('--horizontal', action='store_true')
    args = parser.parse_args()
    try:
        if args.action == '_terminal':
            terminal(args.context)
        elif os.geteuid() == 0:
            raise ValueError('Run in3t as the host user without sudo')
        elif args.action == 'split':
            split(args.horizontal)
        elif args.action == '_sidebar':
            curses.wrapper(choose, True)
        elif args.action == 'desktop':
            if not sys.stdin.isatty():
                raise ValueError('in3t requires an interactive terminal (TTY or ssh -t)')
            native_desktop()
        else:
            context = args.context if args.action == 'enter' else curses.wrapper(choose)
            if context:
                native_desktop(context)
        return 0
    except (ValueError, OSError, KeyError, subprocess.SubprocessError, curses.error) as error:
        print(f'in3t: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
