"""Explicit opt-in runner for declared GUI-context-v1 Yazi plugins.

Plugins are executable code with the user's OS permissions; this is not a sandbox.
Never call `run` without an explicit user action and a visible trust warning.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
try:
    from .contract import PluginContext
except ImportError:
    from contract import PluginContext

_NAME = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
MAX_MANIFEST_BYTES = 16384

class PluginError(RuntimeError):
    pass

class PluginRunner:
    def __init__(self, executable, config_root, runtime_root, timeout=15):
        self.executable = Path(executable).resolve()
        self.config_root = Path(config_root).resolve()
        self.runtime_root = Path(runtime_root).resolve()
        self.timeout = timeout
        if self.runtime_root.drive.upper() != 'G:':
            raise ValueError('插件运行目录必须在 G 盘')

    def discover(self):
        base = self.config_root / 'plugins'
        if not base.is_dir(): return []
        found = []
        for path in base.iterdir():
            if not path.name.endswith('.yazi') or not path.is_dir() or path.is_symlink() or os.path.isjunction(path): continue
            name = path.name[:-5]
            if not _NAME.fullmatch(name): continue
            manifest = path / 'gui-context.json'; main = path / 'main.lua'
            try:
                if manifest.is_symlink() or main.is_symlink() or not main.is_file() or manifest.stat().st_size > MAX_MANIFEST_BYTES: continue
                data = json.loads(manifest.read_text(encoding='utf-8'))
                if isinstance(data, dict) and data.get('api') == 'gui-context-v1': found.append(name)
            except (OSError, ValueError, UnicodeError):
                continue
        return sorted(found)

    def run(self, name, context):
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name not in self.discover():
            raise PluginError('插件不存在或未声明 gui-context-v1')
        if not isinstance(context, PluginContext): raise PluginError('必须传入已冻结的 PluginContext')
        if not self.executable.is_file(): raise PluginError('插件运行器未构建')
        if not self.runtime_root.is_dir(): raise PluginError('插件运行目录不存在')
        job = Path(tempfile.mkdtemp(prefix='plugin-run-', dir=self.runtime_root))
        env = os.environ.copy()
        env.pop('YAZI_GUI_API_TOKEN', None); env.pop('YAZI_GUI_API_PORT', None)
        env.update(YAZI_CONFIG_HOME=str(self.config_root),YAZI_STATE_HOME=str(job/'state'),
                   YAZI_ASSET_HOME=str(job/'asset'),XDG_RUNTIME_DIR=str(job),TEMP=str(job),TMP=str(job))
        payload = json.dumps({'plugin':name,'context':context.as_payload()},ensure_ascii=False).encode('utf-8')
        try:
            result = subprocess.run([str(self.executable)],input=payload,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                env=env,timeout=self.timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except (OSError,subprocess.TimeoutExpired) as exc:
            raise PluginError(f'插件启动失败或超时：{exc}') from exc
        if result.returncode:
            detail = result.stderr.decode('utf-8',errors='replace').strip()
            raise PluginError(f'插件执行失败：{detail or result.returncode}')
        return result.stdout.decode('utf-8',errors='replace').strip()
