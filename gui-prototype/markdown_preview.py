"""Read-only Markdown formatting for Tk text; never executes HTML or loads assets."""
from markdown_it import MarkdownIt


def markdown_segments(source):
    parser = MarkdownIt('commonmark', {'html': False}).enable('table')
    tokens = parser.parse(source)
    output = []
    stack = []
    lists = []
    def add(text, extra=()):
        if text:
            output.append((text, tuple(stack) + tuple(extra)))
    def inline(children):
        marks = []
        for token in children or []:
            if token.type in ('strong_open', 'em_open', 'link_open'):
                marks.append({'strong_open': 'strong', 'em_open': 'em', 'link_open': 'link'}[token.type])
            elif token.type in ('strong_close', 'em_close', 'link_close'):
                if marks: marks.pop()
            elif token.type == 'code_inline':
                add(token.content, tuple(marks) + ('code',))
            elif token.type == 'image':
                add('[图片：' + (token.content or '未命名') + '，预览暂不显示]', tuple(marks))
            elif token.type in ('softbreak', 'hardbreak'):
                add('\n', tuple(marks))
            elif token.type in ('text', 'html_inline'):
                add(token.content, tuple(marks))
    for token in tokens:
        typ = token.type
        if typ == 'heading_open': stack.append(token.tag)
        elif typ == 'heading_close': stack.pop(); add('\n\n')
        elif typ == 'paragraph_close': add('\n\n')
        elif typ == 'inline': inline(token.children)
        elif typ in ('fence', 'code_block'): add(token.content + '\n', ('codeblock',))
        elif typ in ('bullet_list_open', 'ordered_list_open'): lists.append([typ, int(token.attrGet('start') or 1)])
        elif typ in ('bullet_list_close', 'ordered_list_close'):
            if lists: lists.pop()
        elif typ == 'list_item_open':
            if lists and lists[-1][0] == 'ordered_list_open':
                prefix = str(lists[-1][1]) + '. '; lists[-1][1] += 1
            else: prefix = '• '
            add('  ' * max(0, len(lists) - 1) + prefix)
        elif typ == 'blockquote_open': stack.append('quote')
        elif typ == 'blockquote_close': stack.pop()
        elif typ == 'hr': add('────────────────────\n')
        elif typ in ('th_close', 'td_close'): add('  |  ')
        elif typ == 'tr_close': add('\n')
    return output


def render_markdown(widget, segments):
    for level, size in enumerate((21, 18, 16, 14, 13, 12), 1):
        widget.tag_configure(f'h{level}', font=('Microsoft YaHei UI', size, 'bold'), foreground='#50c9bb', spacing1=8)
    widget.tag_configure('strong', font=('Microsoft YaHei UI', 10, 'bold'))
    widget.tag_configure('em', font=('Microsoft YaHei UI', 10, 'italic'))
    widget.tag_configure('code', font=('Consolas', 10), foreground='#f4d49b')
    widget.tag_configure('codeblock', font=('Consolas', 10), background='#203249', lmargin1=12, lmargin2=12)
    widget.tag_configure('quote', foreground='#9bacbf', lmargin1=16, lmargin2=16)
    widget.tag_configure('link', foreground='#8acbff', underline=True)
    for text, tags in segments:
        widget.insert('end', text, tags)
