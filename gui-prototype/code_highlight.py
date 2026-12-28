"""Bounded, off-thread preparation of syntax colours for text previews."""
from pathlib import Path
import time

MAX_HIGHLIGHT_CHARS = 65536
MAX_HIGHLIGHT_SPANS = 8000
LEXERS = {
    '.py': 'python', '.pyw': 'python', '.cpp': 'cpp', '.cxx': 'cpp', '.cc': 'cpp',
    '.hpp': 'cpp', '.hxx': 'cpp', '.h': 'cpp', '.c': 'c', '.lua': 'lua',
    '.js': 'javascript', '.mjs': 'javascript', '.cjs': 'javascript', '.jsx': 'jsx',
    '.ts': 'typescript', '.tsx': 'tsx', '.html': 'html', '.htm': 'html',
    '.css': 'css', '.json': 'json', '.rs': 'rust', '.sh': 'bash', '.ps1': 'powershell',
    '.bat': 'batch', '.cmd': 'batch', '.ini': 'ini', '.cs': 'csharp', '.java': 'java', '.go': 'go',
    '.toml': 'toml', '.yaml': 'yaml', '.yml': 'yaml', '.xml': 'xml', '.sql': 'sql',
}

# Dark/light colours are picked for the field backgrounds in all three palettes.
COLOURS = {
    'keyword': ('#c9aaff', '#7137a6'), 'string': ('#a9d6a5', '#276431'),
    'comment': ('#aebdb3', '#52645a'), 'number': ('#edbf8c', '#87500e'),
    'function': ('#8dcbed', '#175b81'), 'builtin': ('#a6d5d1', '#17665e'),
    'tag': ('#f0aa9c', '#9a3f32'), 'operator': ('#e6c8a7', '#714927'),
}


def prepare_highlight(path, text, cancelled=lambda: False):
    """Return bounded Tk ranges; call only outside the Tk thread.

    An unavailable lexer or optional dependency yields a plain-text preview.
    Tk uses Tcl character offsets; supplementary Unicode characters occupy two
    Tcl indices on Windows, so account for them in column measurements.
    """
    language = LEXERS.get(Path(path).suffix.casefold())
    if not language or cancelled(): return []
    try:
        from pygments import lex
        from pygments.lexers import get_lexer_by_name
        from pygments.token import Comment, Keyword, Literal, Name, Operator
        lexer = get_lexer_by_name(language, stripnl=False, ensurenl=False)
    except (ImportError, ValueError):
        return []
    ranges = []
    line, col = 1, 0
    last_yield = time.perf_counter()
    for i, (token, value) in enumerate(lex(text[:MAX_HIGHLIGHT_CHARS], lexer)):
        if cancelled(): return []
        if i % 128 == 0 and time.perf_counter()-last_yield >= .004:
            time.sleep(.001)
            last_yield = time.perf_counter()
        if token in Comment: tag = 'comment'
        elif token in Keyword: tag = 'keyword'
        elif token in Literal.String: tag = 'string'
        elif token in Literal.Number: tag = 'number'
        elif token in Name.Function: tag = 'function'
        elif token in Name.Builtin: tag = 'builtin'
        elif token in Name.Tag: tag = 'tag'
        elif token in Operator: tag = 'operator'
        else: tag = None
        start = f'{line}.{col}'
        pieces = value.split('\n')
        if len(pieces) > 1:
            line += len(pieces) - 1
            col = len(pieces[-1].encode('utf-16-le')) // 2
        else:
            col += len(value.encode('utf-16-le')) // 2
        if tag and value and len(ranges) < MAX_HIGHLIGHT_SPANS:
            ranges.append((tag, start, f'{line}.{col}'))
        if len(ranges) >= MAX_HIGHLIGHT_SPANS: break
    return ranges


def apply_highlight(widget, spans, palette, *, origin='1.0', reset=True):
    """Apply prepared ranges on the Tk thread; caller inserts text first."""
    field = palette['field'].lstrip('#')
    dark = sum(int(field[i:i+2], 16) for i in (0, 2, 4)) < 384
    grouped = {name: [] for name in COLOURS}
    for name in grouped:
        tag = 'syntax_' + name
        if reset: widget.tag_remove(tag, '1.0', 'end')
        widget.tag_configure(tag, foreground=palette.get('syntax', {}).get(name, COLOURS[name][0 if dark else 1]))
    origin_line, origin_col = (int(n) for n in widget.index(origin).split('.'))
    def offset(index):
        line, col = (int(n) for n in index.split('.'))
        return f'{origin_line + line - 1}.{col + (origin_col if line == 1 else 0)}'
    for name, start, end in spans:
        if name in grouped:
            grouped[name].extend((start, end) if origin_line == 1 and not origin_col else (offset(start), offset(end)))
    for name, indices in grouped.items():
        for pos in range(0, len(indices), 500):
            widget.tag_add('syntax_' + name, *indices[pos:pos + 500])
