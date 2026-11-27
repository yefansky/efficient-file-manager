"""Semantic palettes for the file workspace; values describe purpose, not widgets."""
THEMES = {
    '石墨': dict(page='#171a1c', surface='#202427', field='#171c1e', text='#edf1ed', muted='#bac6bf',
               accent='#70c7a6', control='#303a37', primary='#365b4f', selected='#315d50', on_selected='#ffffff',
               status='#111815', border='#51675c', tab='#303a37', tab_text='#c7d3cb', hover='#40534a',
               error='#ffb8a9', code='#f4d49b', codeblock='#2b3530', link='#a9dcd1'),
    '纸白': dict(page='#e9edeb', surface='#ffffff', field='#f5f7f6', text='#182620', muted='#475c52',
               accent='#126b50', control='#e3ebe6', primary='#c6dfd1', selected='#c8e4d3', on_selected='#173c2c',
               status='#dae5df', border='#829d8e', tab='#dbe5de', tab_text='#40564a', hover='#cedfd3',
               error='#9b3024', code='#874300', codeblock='#edf3ee', link='#126b72'),
    '暖纸': dict(page='#eae3d8', surface='#fffaf1', field='#f6eee1', text='#30251c', muted='#685343',
               accent='#8b4325', control='#eee2d0', primary='#e3c6aa', selected='#efd5b7', on_selected='#512817',
               status='#e7d7c3', border='#a88b73', tab='#e8dac7', tab_text='#6a5140', hover='#ddc8ad',
               error='#a52f25', code='#7a4315', codeblock='#f1e5d3', link='#745026'),
}
DEFAULT_THEME = '石墨'

# The old UI colours map to semantic roles. New widgets are restyled on creation.
BASE_ROLES = {
    '#101a2a':'page', '#18273a':'surface', '#e6edf7':'text', '#9bacbf':'muted',
    '#50c9bb':'accent', '#263b50':'control', '#24596a':'selected', '#0d1928':'field',
    '#111e2d':'field', '#0a1421':'status', '#ffb4a9':'error', '#f4d49b':'code',
    '#203249':'codeblock', '#8acbff':'link', '#ffffff':'on_selected',
}

# Theme preferences are independent from tab/session data and replaced atomically.
def load_preference(path):
    import json
    from pathlib import Path
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return DEFAULT_THEME
    if len(raw) > 4096:
        raise ValueError('配色记录过大，不会覆盖')
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError) as exc:
        raise ValueError('配色记录损坏，不会覆盖') from exc
    if (not isinstance(data, dict) or set(data) != {'version', 'theme'} or type(data['version']) is not int
            or data['version'] != 1 or not isinstance(data['theme'], str) or data['theme'] not in THEMES):
        raise ValueError('配色记录格式不支持，不会覆盖')
    return data['theme']


def save_preference(path, name):
    import json, os, tempfile
    from pathlib import Path
    if name not in THEMES:
        raise ValueError('未知配色')
    path = Path(path)
    temp = None
    try:
        fd, temp = tempfile.mkstemp(prefix='.appearance-', suffix='.tmp', dir=path.parent)
        with os.fdopen(fd, 'wb') as out:
            out.write((json.dumps({'version': 1, 'theme': name}, ensure_ascii=False) + '\n').encode('utf-8'))
            out.flush(); os.fsync(out.fileno())
        os.replace(temp, path)
        temp = None
    finally:
        if temp:
            try: os.unlink(temp)
            except FileNotFoundError: pass
