"""Independent editor palettes for source views. Keep Markdown on its own palette."""
import json
import os
import re
import tempfile
import tkinter as tk
from tkinter import colorchooser

from code_highlight import COLOURS

DEFAULT = '现代深灰'
FOLLOW = '跟随界面'
# background, text, selection, keyword, string, comment, number, function, builtin, tag, operator
SCHEMES = {
    DEFAULT: '1f1f1f d4d4d4 264f78 c586c0 ce9178 80b26b b5cea8 dcdcaa 4ec9b0 71baff d4d4d4',
    'One Dark': '282c34 abb2bf 414e67 c678dd 98c379 9199a9 d19a66 61afef 56b6c2 e06c75 75cbd5',
    'Dracula': '282a36 f8f8f2 44475a ff79c6 f1fa8c 97a4cf bd93f9 50fa7b 8be9fd ff79c6 ff79c6',
    'Tokyo Night': '1a1b26 c0caf5 33467c bb9af7 9ece6a 8996bf ff9e64 7aa2f7 7dcfff f7768e 89ddff',
    'GitHub 浅色': 'ffffff 24292f b6d7ff cf222e 0a3069 57606a 0550ae 6639ba 953800 116329 cf222e',
}
NAMES = (*SCHEMES, FOLLOW)


def luminance(color):
    def channel(i):
        x = int(color[i:i+2], 16) / 255
        return x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4
    return sum(channel(i) * w for i, w in zip((1, 3, 5), (.2126, .7152, .0722)))


def readable(color, background):
    """Move toward the higher contrast endpoint only when necessary."""
    base = luminance(background) + .05
    target = 255 if base < (1.05 * .05) ** .5 else 0
    rgb = [int(color[i:i+2], 16) for i in (1, 3, 5)]
    for level in range(33):
        value = luminance(color) + .05
        if max(value / base, base / value) >= 4.5:
            break
        color = '#' + ''.join(f'{round(v + (target-v)*(level+1)/32):02x}' for v in rgb)
    return color


def resolve(name, backgrounds, workspace):
    if name == FOLLOW:
        bg, text, selection = (workspace[key] for key in ('field', 'text', 'selected'))
        index = 0 if luminance(bg) < .18 else 1
        syntax = {k: v[index] for k, v in COLOURS.items()}
    else:
        bg, text, selection, *colors = ['#' + v for v in SCHEMES[name].split()]
        syntax = dict(zip(COLOURS, colors, strict=True))
    bg = backgrounds.get(name, bg)
    if name in backgrounds:
        selection = '#385887' if luminance(bg) < .18 else '#bad9ff'
    return dict(field=bg, text=readable(text, bg), selected=selection,
                on_selected=readable(text, selection),
                syntax={k: readable(v, bg) for k, v in syntax.items()})


def load(path):
    try:
        with path.open('rb') as f:
            data = json.loads(f.read(4097).decode('utf-8'))
            if f.tell() > 4096:
                raise ValueError('代码配色记录过大')
    except FileNotFoundError:
        return DEFAULT, {}
    if (not isinstance(data, dict) or data.get('version') != 1 or data.get('name') not in NAMES
            or not isinstance(data.get('backgrounds'), dict)
            or any(k not in NAMES or not isinstance(v, str) or not re.fullmatch('#[0-9a-fA-F]{6}', v)
                   for k, v in data['backgrounds'].items())):
        raise ValueError('代码配色记录格式错误')
    return data['name'], data['backgrounds']


def save(path, name, backgrounds):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = f.name
    try:
        with open(temp, 'w', encoding='utf-8') as out:
            json.dump(dict(version=1, name=name, backgrounds=backgrounds), out, ensure_ascii=False)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def button(parent, app):
    """Share the current choice between preview, reading tabs and settings."""
    control = tk.Menubutton(parent, textvariable=app.code_label, relief='flat', cursor='hand2',
                            padx=9, pady=3, bg='#263b50', fg='#e6edf7')
    menu = tk.Menu(control, tearoff=False)
    control.configure(menu=menu)

    def choose():
        bg = colorchooser.askcolor(parent=control, initialcolor=app.code_palette['field'],
                                  title='选择代码底色')[1]
        if bg:
            app.apply_code_theme(app.code_name, background=bg)

    def populate():
        menu.delete(0, 'end')
        for name in NAMES:
            p = resolve(name, app.code_backgrounds, app.palette)
            menu.add_command(label=('✓  ' if app.code_name == name else '     ') + name,
                             background=p['field'], foreground=p['text'],
                             command=lambda n=name: app.apply_code_theme(n))
        menu.add_separator()
        menu.add_command(label='自定义底色…', command=choose)
        menu.add_command(label='恢复主题底色', state='normal' if app.code_name in app.code_backgrounds else 'disabled',
                         command=lambda: app.apply_code_theme(app.code_name, background=''))

        zoom = app.zoom_controller
        menu.add_separator()
        menu.add_command(label=f'恢复代码字号（当前 {zoom.code_value}%）',
                         state='normal' if zoom.code_value != 100 else 'disabled',
                         command=lambda: zoom.set_code(100))

    menu.configure(postcommand=populate)
    return control
