"""Explicit registry for trusted built-in, read-only preview plugins.

This registry does not discover or import arbitrary user-provided Python code.
Handlers run on a worker and may not access Tk widgets.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class PreviewResult:
    kind: str
    text: str
    image_png: bytes | None = None


class PreviewRegistry:
    def __init__(self):
        self._handlers = {}

    def register(self, suffixes, handler: Callable):
        for suffix in suffixes:
            key = str(suffix).casefold()
            if not key.startswith('.') or key in self._handlers:
                raise ValueError(f'预览插件扩展名无效或重复：{suffix}')
            self._handlers[key] = handler

    def supports(self, path):
        return Path(path).suffix.casefold() in self._handlers

    def prepare(self, path, cancelled=lambda: False):
        handler = self._handlers.get(Path(path).suffix.casefold())
        if handler is None:
            raise ValueError('没有适用于此文件的预览插件')
        result = handler(Path(path), cancelled)
        if not isinstance(result, PreviewResult) or result.kind not in ('text', 'image'):
            raise ValueError('预览插件返回格式无效')
        return result


def builtin_registry():
    registry = PreviewRegistry()
    from preview_builtin import register
    register(registry)
    from preview_extra_formats import register as register_extra
    register_extra(registry)
    return registry
