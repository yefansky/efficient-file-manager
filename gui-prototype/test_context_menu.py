import os
from pathlib import Path
import tempfile
import shutil
import subprocess
import threading
import time
import unittest
from unittest.mock import Mock, patch
import tkinter as tk

from context_menu import (ComparisonSelection, ContextMenu, ExternalToolError, open_console,
                          launch_svn, launch_git, local_status, reveal_in_explorer, open_external,
                          SVN_ACTIONS, GIT_ACTIONS, CONFIRM_ACTIONS, SVN_NETWORK_ACTIONS)

class ContextMenuTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.root = Path(self.tmp.name)
        self.left = self.root / '中文 左空格.txt'; self.left.write_text('left', encoding='utf-8')
        self.right = self.root / '中文 & 右.txt'; self.right.write_text('right', encoding='utf-8')
        self.folder = self.root / '文件夹'; self.folder.mkdir()
        self.exe = self.root / 'tool path.exe'; self.exe.touch()
    def tearDown(self): self.tmp.cleanup()

    def test_console_uses_directory_as_cwd_without_shell_interpolation(self):
        folder = self.root / '中文 & 空格'; folder.mkdir()
        capture = Mock()
        open_console(folder, popen=capture)
        self.assertEqual(capture.call_args.kwargs['cwd'], str(folder))
        self.assertFalse(capture.call_args.kwargs['shell'])
        self.assertEqual(capture.call_args.kwargs['creationflags'], subprocess.CREATE_NEW_CONSOLE)
        self.assertEqual(len(capture.call_args.args[0]), 1)
        with self.assertRaises(ExternalToolError): open_console(self.left, popen=capture)

    def test_console_menu_distinguishes_folder_and_current_directory(self):
        root = tk.Tk(); root.withdraw()
        try:
            current = Mock(); ctx = ContextMenu(root, {'console_current': current})
            menu = ctx.create(self.folder, True)
            labels = [menu.entrycget(i, 'label') for i in range(menu.index('end') + 1) if menu.type(i) == 'command']
            self.assertIn('在此文件夹打开控制台', labels)
            self.assertIn('在当前目录打开控制台', labels)
            with patch('context_menu.open_console') as launch:
                index = next(i for i in range(menu.index('end') + 1)
                             if menu.type(i) == 'command' and menu.entrycget(i, 'label') == '在此文件夹打开控制台')
                menu.invoke(index)
                launch.assert_called_once_with(self.folder)
            menu.destroy()
        finally:
            root.destroy()

    def test_open_menu_is_not_repainted_by_async_status(self):
        context = ContextMenu(None, {})
        menu = Mock()
        finished = threading.Event()
        def status(path, kind):
            if kind == 'git': finished.set()
            return '正常'
        def popup(*args):
            self.assertTrue(finished.wait(3))
        menu.tk_popup.side_effect = popup
        with context._status_lock:
            context._status_cache.clear()
            context._status_pending.clear()
        with patch.object(context, 'create', return_value=menu), patch('context_menu.local_status', side_effect=status):
            context.show(10, 20, self.left)
        menu.entryconfigure.assert_not_called()

    def test_rapid_distinct_paths_limit_background_workers(self):
        context = ContextMenu(None, {})
        gate = threading.Event()
        started = []
        def slow_status(path, kind):
            if kind == 'svn': started.append(str(path))
            gate.wait(5)
            return '正常'
        with context._status_lock:
            context._status_cache.clear()
        try:
            with patch('context_menu.local_status', side_effect=slow_status):
                for i in range(50): context._status_async(self.root / str(i))
                deadline = time.monotonic() + 2
                while len(started) < 2 and time.monotonic() < deadline: time.sleep(.01)
                self.assertEqual(len(started), 2)
                with context._status_lock:
                    self.assertLessEqual(len(context._status_pending), 2)
                gate.set()
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    with context._status_lock:
                        if not context._status_pending: break
                    time.sleep(.01)
        finally:
            gate.set()
    def test_svn_parameters_are_argument_array_and_object_frozen(self):
        capture = Mock()
        launch_svn(self.left, 'log', self.exe, popen=capture)
        capture.assert_called_once_with([str(self.exe), '/command:log', f'/path:{self.left}'], shell=False)
        with self.assertRaises(ExternalToolError): launch_svn(self.left, 'unsafe', self.exe, popen=capture)
        with self.assertRaises(ExternalToolError): launch_svn(self.left, 'log', self.root/'missing.exe', popen=capture)
    def test_version_control_actions_and_confirmation(self):
        capture=Mock()
        launch_git(self.right, 'commit', self.exe, popen=capture)
        capture.assert_called_once_with([str(self.exe), '/command:commit', f'/path:{self.right}'], shell=False)
        with self.assertRaises(ExternalToolError): launch_git(self.left, 'unsafe', self.exe, popen=capture)
        for action in ('commit', 'update', 'cleanup'):
            capture.reset_mock(); launch_svn(self.left, action, self.exe, popen=capture)
            capture.assert_called_once_with([str(self.exe), '/command:'+action, f'/path:{self.left}'], shell=False)
        root = tk.Tk(); root.withdraw()
        try:
            menu = ContextMenu(root, {})
            with patch('context_menu.messagebox.askyesno', return_value=False), patch('context_menu.launch_svn') as launch:
                menu._vcs_action('svn', self.left, '更新…', 'update'); launch.assert_not_called()
            with patch('context_menu.messagebox.askyesno', return_value=True), patch('context_menu.launch_svn') as launch:
                menu._vcs_action('svn', self.left, '更新…', 'update'); launch.assert_called_once_with(self.left, 'update')
            actual=menu.create(self.left)
            cascades=[actual.entrycget(i,'label') for i in range(actual.index('end')+1) if actual.type(i)=='cascade']
            self.assertEqual(cascades, ['SVN 操作', 'GIT 操作'])
        finally: root.update_idletasks(); root.destroy()
    def test_local_status_is_bounded_and_parsed(self):
        def done(output=b'', code=0):
            result=Mock(); result.returncode=code; result.stdout=output; return result
        run=Mock(return_value=done(b'<status><target><entry><wc-status item="modified"/></entry></target></status>'))
        with patch('context_menu.shutil.which',return_value='svn.exe'):
            self.assertEqual(local_status(self.left, 'svn', run=run), '已修改')
            args, opts=run.call_args; self.assertEqual(args[0][-1],str(self.left)+'@'); self.assertEqual(opts['timeout'],3)
        with patch('context_menu.shutil.which',return_value='git.exe'):
            run.return_value=done(b' M test.py\n')
            self.assertEqual(local_status(self.left,'git',run=run),'有本地更改')
            self.assertIn('--',run.call_args.args[0]); self.assertFalse(run.call_args.kwargs.get('shell',False))
            run.return_value=done(b''); self.assertEqual(local_status(self.left,'git',run=run),'正常或被忽略')
            run.side_effect=__import__('subprocess').TimeoutExpired('git',3)
            self.assertEqual(local_status(self.left,'git',run=run),'读取超时')
    def test_common_vcs_commands_and_frozen_target_are_safe(self):
        root = tk.Tk(); root.withdraw()
        try:
            context = ContextMenu(root, {})
            expected_svn = {'checkout', 'conflicteditor', 'revisiongraph', 'copy', 'rename',
                            'remove', 'lock', 'unlock', 'properties', 'createpatch', 'export'}
            expected_git = {'clone', 'conflicteditor', 'resolve', 'rename', 'remove', 'ignore',
                            'stashapply', 'stashpop', 'subupdate', 'subsync', 'reflog', 'refbrowse'}
            self.assertTrue(expected_svn <= {cmd for _, cmd in SVN_ACTIONS})
            self.assertTrue(expected_git <= {cmd for _, cmd in GIT_ACTIONS})
            for kind, actions in (('svn', SVN_ACTIONS), ('git', GIT_ACTIONS)):
                function = 'context_menu.launch_' + kind
                with patch('context_menu.messagebox.askyesno', return_value=False) as confirm, patch(function) as launch:
                    for label, command in actions:
                        if command in CONFIRM_ACTIONS or (kind == 'svn' and command in SVN_NETWORK_ACTIONS):
                            context._vcs_action(kind, self.left, label, command)
                    launch.assert_not_called()
                    self.assertGreater(confirm.call_count, 10)
                with patch('context_menu.messagebox.askyesno', return_value=True), patch(function) as launch:
                    context._vcs_action(kind, self.right, '重命名…', 'rename')
                    launch.assert_called_once_with(self.right, 'rename')
            for is_dir, target in ((False, self.left), (True, self.folder)):
                menu = context.create(target, is_dir)
                for i in range(menu.index('end') + 1):
                    if menu.type(i) != 'cascade': continue
                    submenu = root.nametowidget(menu.entrycget(i, 'menu'))
                    for j in range(submenu.index('end') + 1):
                        if submenu.entrycget(j, 'label') in ('检出到此目录…', '克隆到此目录…'):
                            self.assertEqual(submenu.entrycget(j, 'state'), 'normal' if is_dir else 'disabled')
        finally:
            root.update_idletasks(); root.destroy()
    def test_real_local_vcs_status_in_isolated_repositories(self):
        git=shutil.which('git'); svn=shutil.which('svn'); admin=shutil.which('svnadmin')
        if not (git and svn and admin): self.skipTest('本机缺少 git / svn / svnadmin')
        flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
        env=os.environ.copy(); env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                                          GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0')
        folder=self.root/'git repo'; folder.mkdir()
        subprocess.run([git,'init','-q',str(folder)],check=True,env=env,creationflags=flags,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        target=folder/'中文 @ 文件.py'; target.write_text('print(1)',encoding='utf-8')
        self.assertEqual(local_status(target,'git'),'有本地更改')
        self.assertEqual(local_status(folder,'git'),'有本地更改')
        repo=self.root/'svn repo'; wc=self.root/'svn 工作副本'
        subprocess.run([admin,'create',str(repo)],check=True,env=env,creationflags=flags,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        subprocess.run([svn,'checkout','--non-interactive',repo.as_uri(),str(wc)],check=True,env=env,creationflags=flags,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        svnfile=wc/'中文 @ 文件.txt'; svnfile.write_text('abc',encoding='utf-8')
        self.assertEqual(local_status(svnfile,'svn'),'未纳入版本控制')
        self.assertEqual(local_status(wc,'svn'),'正常')
    def test_beyond_compare_order_type_missing_and_clear(self):
        selection = ComparisonSelection(); capture = Mock()
        with self.assertRaises(ExternalToolError): selection.compare(self.right, self.exe, popen=capture)
        selection.select_first(self.left)
        selection.compare(self.right, self.exe, popen=capture)
        capture.assert_called_once_with([str(self.exe), str(self.left), str(self.right)], shell=False)
        with self.assertRaises(ExternalToolError): selection.compare(self.folder, self.exe, popen=capture)
        with self.assertRaises(ExternalToolError): selection.compare(self.right, self.root/'missing.exe', popen=capture)
        self.assertEqual(selection.first, self.left)
        selection.clear(); self.assertIsNone(selection.first)
    def test_reveal_uses_single_object_argument(self):
        capture = Mock(); reveal_in_explorer(self.left, popen=capture)
        capture.assert_called_once_with(['explorer.exe', '/select,' + str(self.left)], shell=False)
    def test_external_picker_bypasses_shell_verbs(self):
        with patch('context_menu._open_with') as picker, patch('context_menu.subprocess.run') as run:
            open_external(self.right, choose_application=True)
            picker.assert_called_once_with(self.right)
            run.assert_not_called()
            with self.assertRaises(ExternalToolError): open_external(self.folder)
            with self.assertRaises(ExternalToolError): open_external(self.root/'不存在.txt')
            picker.side_effect = OSError('dialog failed')
            with self.assertRaises(ExternalToolError): open_external(self.left, choose_application=True)

    def test_native_picker_cancel_and_failure(self):
        with patch('ctypes.windll.shell32.SHOpenWithDialog') as dialog, \
             patch('tkinter.filedialog.askopenfilename') as browse, \
             patch('context_menu.subprocess.Popen') as launch:
            dialog.return_value = -2147023673  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
            open_external(self.right, choose_application=True)
            browse.assert_not_called()
            info = dialog.call_args.args[1]._obj
            self.assertEqual((info.file, info.flags), (str(self.right), 4))
            dialog.return_value = -2147467259
            browse.return_value = ''
            open_external(self.right, choose_application=True)
            launch.assert_not_called()
            browse.return_value = str(self.exe)
            open_external(self.right, choose_application=True)
            launch.assert_called_once_with([str(self.exe), str(self.right)], shell=False)

    def test_webpage_browser_and_explicit_choice(self):
        with patch('context_menu._has_file_choice', return_value=False) as choice, \
             patch('context_menu._default_browser', return_value='browser.exe') as browser, \
             patch('context_menu.subprocess.run') as run, patch('context_menu.subprocess.Popen') as launch:
            for ext in ('.HTML', '.htm'):
                page = self.root / ('中文 & # 100%' + ext)
                page.touch()
                open_external(page)
                launch.assert_called_once_with(['browser.exe', page.as_uri()], shell=False)
                launch.reset_mock()
            run.assert_not_called()
            choice.return_value = True
            run.return_value.returncode = 0
            open_external(page)
            launch.assert_not_called()
            run.return_value.returncode = 1155
            open_external(page)
            launch.assert_called_once_with(['browser.exe', page.as_uri()], shell=False)
            browser.return_value = None
            choice.return_value = False
            run.return_value.returncode = 0
            run.reset_mock()
            open_external(page)
            run.assert_called_once()

    def test_external_open_runs_shell_in_fresh_process(self):
        from types import SimpleNamespace
        with patch('context_menu.os.name', 'nt'), patch('context_menu.subprocess.run', return_value=SimpleNamespace(returncode=0, stderr=b'')) as run:
            open_external(self.right)
            args, options = run.call_args
            self.assertEqual(args[0][-2:], [str(self.right), 'open'])
            self.assertFalse(options['shell'])
        with patch('context_menu.os.name', 'nt'), patch('context_menu.subprocess.run', return_value=SimpleNamespace(returncode=1, stderr=b'no association')):
            with self.assertRaises(ExternalToolError): open_external(self.right)
        with patch('context_menu.os.name', 'nt'), patch('context_menu.subprocess.run', side_effect=subprocess.TimeoutExpired('helper', 15)):
            with self.assertRaisesRegex(ExternalToolError, '可能仍会启动'): open_external(self.right)
    def test_no_association_uses_validated_system_fallback_only_for_open(self):
        from types import SimpleNamespace
        with patch('context_menu.os.name', 'nt'), patch('context_menu.subprocess.run', return_value=SimpleNamespace(returncode=1155, stderr=b'')), patch('context_menu._association_argv', return_value=['C:/app.exe', str(self.right)]) as resolve, patch('context_menu.subprocess.Popen') as launch:
            open_external(self.right)
            resolve.assert_called_once_with(self.right)
            launch.assert_called_once_with(['C:/app.exe', str(self.right)], shell=False)
            resolve.reset_mock(); launch.reset_mock()
            with patch('context_menu._open_with') as picker:
                open_external(self.right, choose_application=True)
                picker.assert_called_once_with(self.right)
            resolve.assert_not_called(); launch.assert_not_called()
        with patch('context_menu.os.name', 'nt'), patch('context_menu.subprocess.run', return_value=SimpleNamespace(returncode=5, stderr=b'')), patch('context_menu._association_argv') as resolve:
            with self.assertRaisesRegex(ExternalToolError, '错误码 5'): open_external(self.right)
            resolve.assert_not_called()
    def test_fallback_rejects_complex_or_non_executable_associations(self):
        from context_menu import _validated_association_args
        executable = self.root/'app.exe'; executable.write_bytes(b'fixture')
        self.assertEqual(_validated_association_args([str(executable), '%1'], self.right), [str(executable), str(self.right)])
        for args in ([str(executable), '%1', '--extra'], [str(executable), '%*'], ['cmd.exe', '/c', '%1'], [str(self.right), '%1'], ['%APP%/app.exe', '%1']):
            with self.subTest(args=args), self.assertRaises(ExternalToolError):
                _validated_association_args(args, self.right)
    def test_external_menu_uses_frozen_file_only(self):
        root = tk.Tk(); root.withdraw()
        try:
            context = ContextMenu(root, {})
            filemenu = context.create(self.right, False)
            labels = [filemenu.entrycget(i, 'label') if filemenu.type(i) == 'command' else ''
                      for i in range(filemenu.index('end') + 1)]
            with patch('context_menu.open_external') as launch:
                filemenu.invoke(labels.index('用默认程序打开'))
                launch.assert_called_once_with(self.right)
                launch.reset_mock()
                filemenu.invoke(labels.index('选择外部程序打开…'))
                launch.assert_called_once_with(self.right, choose_application=True)
            directory = context.create(self.folder, True)
            dirlabels = [directory.entrycget(i, 'label') if directory.type(i) == 'command' else ''
                         for i in range(directory.index('end') + 1)]
            self.assertNotIn('用默认程序打开', dirlabels)
            self.assertNotIn('选择外部程序打开…', dirlabels)
        finally:
            root.destroy()
    def test_menu_file_directory_blank_and_frozen_target(self):
        root = tk.Tk(); root.withdraw()
        try:
            seen=[]; menu=ContextMenu(root, {'open':lambda p:seen.append(p), 'enter':lambda p:seen.append(p),
                                           'copy':lambda p:seen.append(p), 'move':lambda p:seen.append(p),
                                           'refresh':lambda:seen.append('refresh')})
            filemenu=menu.create(self.left,False)
            filemenu.invoke(0); self.assertEqual(seen[-1],self.left)
            labels = [filemenu.entrycget(i, 'label') if filemenu.type(i) == 'command' else ''
                      for i in range(filemenu.index('end') + 1)]
            self.assertEqual(filemenu.entrycget(labels.index('复制到另一侧  F5'), 'state'), 'normal')
            directory=menu.create(self.folder,True)
            dir_labels = [directory.entrycget(i, 'label') if directory.type(i) == 'command' else ''
                          for i in range(directory.index('end') + 1)]
            self.assertEqual(directory.entrycget(dir_labels.index('复制到另一侧  F5'), 'state'), 'normal')
            self.assertEqual(directory.entrycget(dir_labels.index('剪切迁移到另一侧  F6'), 'state'), 'normal')
            directory.invoke(0); self.assertEqual(seen[-1],self.folder)
            blank=menu.create(); self.assertEqual(blank.index('end'),0); blank.invoke(0); self.assertEqual(seen[-1],'refresh')
        finally: root.destroy()

if __name__ == '__main__': unittest.main(verbosity=2)
