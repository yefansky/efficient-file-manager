"""Explicit GUI context for adapter-aware plugins; not Yazi's native cx/Scope."""
import ntpath
from dataclasses import dataclass

@dataclass(frozen=True)
class PluginContext:
    active_side: str
    source_dir: str
    target_dir: str
    selected_paths: tuple[str, ...]
    active_tab_id: str
    target_tab_id: str
    mode: str
    version: int = 1

    @classmethod
    def from_snapshot(cls, value):
        if not isinstance(value, dict):
            raise ValueError('插件上下文必须是对象')
        try:
            side = value['active_side']; source = value['source_dir']; target = value['target_dir']
            selection = value['selected_paths']; source_tab = value['active_tab_id']; target_tab = value['target_tab_id']; mode = value['mode']
        except KeyError as exc:
            raise ValueError(f'插件上下文缺少字段：{exc.args[0]}') from exc
        if side not in ('left', 'right') or mode not in ('dual', 'focus'):
            raise ValueError('活动侧或模式不合法')
        def text(name, item):
            if not isinstance(item, str) or not item or '\x00' in item or len(item) > 32767:
                raise ValueError(f'{name} 不合法')
            return item
        source = text('源目录', source); target = text('目标目录', target)
        if not ntpath.isabs(source) or not ntpath.isabs(target):
            raise ValueError('源目录和目标目录必须是绝对路径')
        source_tab = text('源标签 ID', source_tab); target_tab = text('目标标签 ID', target_tab)
        if not isinstance(selection, (list, tuple)) or len(selection) > 10000:
            raise ValueError('选中项列表不合法')
        selected = tuple(text('选中路径', p) for p in selection)
        for path in selected:
            if not ntpath.isabs(path) or ntpath.normcase(ntpath.normpath(ntpath.dirname(path))) != ntpath.normcase(ntpath.normpath(source)):
                raise ValueError('选中项必须属于源目录')
        return cls(side, source, target, selected, source_tab, target_tab, mode)

    def as_payload(self):
        return {'version': self.version, 'active_side': self.active_side, 'source_dir': self.source_dir,
                'target_dir': self.target_dir, 'selected_paths': list(self.selected_paths),
                'active_tab_id': self.active_tab_id, 'target_tab_id': self.target_tab_id, 'mode': self.mode}
