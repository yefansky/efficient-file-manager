"""Credential isolation at real subprocess launch boundaries."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from plugin_context.contract import PluginContext
from plugin_context.runner import PluginError, PluginRunner
from preview_extra_formats import _model


class ChildCredentialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'YAZI_GUI_API_TOKEN': 'private-token-' * 4, 'YAZI_GUI_API_PORT': '43129'})
        self.env.start()

    def tearDown(self):
        self.env.stop(); self.temp.cleanup()

    def assert_redacted(self, call):
        child_env = call.kwargs['env']
        self.assertNotIn('YAZI_GUI_API_TOKEN', child_env)
        self.assertNotIn('YAZI_GUI_API_PORT', child_env)

    def test_model_renderer_launch_has_no_api_credentials(self):
        model = self.root / 'model.obj'; model.write_text('v 0 0 0', encoding='utf-8')
        with patch('preview_extra_formats.start_limited', side_effect=OSError('test')) as launch:
            _model(model, lambda: False)
        self.assertTrue(launch.called); self.assert_redacted(launch.call_args)

    def test_plugin_runner_launch_has_no_api_credentials(self):
        executable = self.root / 'runner.exe'; executable.touch()
        config = self.root / 'config'; config.mkdir()
        runtime = self.root / 'runtime'; runtime.mkdir()
        runner = PluginRunner(executable, config, runtime)
        context = PluginContext('left', str(self.root), str(self.root), (), 'left', 'right', 'dual')
        with patch.object(runner, 'discover', return_value=['sample']), \
             patch('plugin_context.runner.subprocess.run', side_effect=OSError('test')) as launch:
            with self.assertRaises(PluginError): runner.run('sample', context)
        self.assertTrue(launch.called); self.assert_redacted(launch.call_args)


if __name__ == '__main__': unittest.main()
