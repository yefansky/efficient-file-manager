"""Native Tortoise icon extraction and context-menu icon wiring."""
import io
import os
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import patch

from context_menu import ContextMenu, SVN_ACTIONS, GIT_ACTIONS
import vcs_icons


def submenu_for(root, menu, label):
    for index in range(menu.index('end') + 1):
        if menu.type(index) == 'cascade' and menu.entrycget(index, 'label') == label:
            return index, root.nametowidget(menu.entrycget(index, 'menu'))
    raise AssertionError(f'missing submenu: {label}')


def command_images(submenu):
    return [str(submenu.entrycget(i, 'image')) for i in range(submenu.index('end') + 1)
            if submenu.type(i) == 'command']


def fake_native_icons():
    from PIL import Image
    def png(color):
        output = io.BytesIO()
        Image.new('RGBA', (16, 16), color).save(output, 'PNG')
        return output.getvalue()
    result = {}
    for kind, actions in (('svn', SVN_ACTIONS), ('git', GIT_ACTIONS)):
        resources = vcs_icons.NATIVE_ICON_SETS[kind].action_resources
        ids = sorted({resources[command] for _, command in actions})
        colors = {resource_id: index + 1 for index, resource_id in enumerate(ids)}
        fake = {command: png((colors[resources[command]], 200, 200, 255))
                for _, command in actions}
        if kind == 'svn':
            fake['__file__'] = png((250, 20, 20, 255))
            fake['__folder__'] = png((20, 250, 20, 255))
        else:
            fake['__file__'] = png((20, 20, 250, 255))
            fake['__folder__'] = png((250, 250, 20, 255))
        result[kind] = fake
    return result


class VcsIconMappingTests(unittest.TestCase):
    def test_registered_icon_sets_cover_every_action(self):
        for kind, actions in (('svn', SVN_ACTIONS), ('git', GIT_ACTIONS)):
            with self.subTest(kind=kind):
                icon_set = vcs_icons.NATIVE_ICON_SETS[kind]
                commands = {command for _, command in actions}
                self.assertTrue(commands <= set(icon_set.action_resources))
                self.assertEqual(set(icon_set.menu_resources), {'__file__', '__folder__'})
        svn_ids = [vcs_icons.SVN_ACTION_ICON_RESOURCES[command] for _, command in SVN_ACTIONS]
        self.assertEqual(len(svn_ids), len(set(svn_ids)))
        git = vcs_icons.GIT_ACTION_ICON_RESOURCES
        self.assertEqual(git['pull'], 5)
        self.assertEqual(git['push'], 5166)
        self.assertEqual(git['fetch'], 122)
        self.assertEqual(git['stashsave'], 5161)
        self.assertEqual(git['stashapply'], 5162)
        self.assertEqual(git['stashpop'], 5162)

    def test_unknown_icon_set_returns_empty(self):
        self.assertIsNone(vcs_icons.find_icon_library('unknown'))
        self.assertEqual(vcs_icons.native_icons('unknown'), {})

    def test_menu_uses_native_images_for_both_clients(self):
        fake = fake_native_icons()
        root = tk.Tk(); root.withdraw()
        try:
            with patch('context_menu.native_icons', side_effect=lambda kind, executable=None: fake[kind]):
                folder_menu = ContextMenu(root, {}).create(Path.cwd(), True)
            svn_index, svn_submenu = submenu_for(root, folder_menu, 'SVN 操作')
            git_index, git_submenu = submenu_for(root, folder_menu, 'GIT 操作')
            svn_images = command_images(svn_submenu)
            git_images = command_images(git_submenu)
            self.assertEqual(len(svn_images), len(SVN_ACTIONS))
            self.assertEqual(len(set(svn_images)), len(SVN_ACTIONS))
            git_resources = vcs_icons.GIT_ACTION_ICON_RESOURCES
            git_unique = {git_resources[command] for _, command in GIT_ACTIONS}
            self.assertEqual(len(git_images), len(GIT_ACTIONS))
            self.assertEqual(len(set(git_images)), len(git_unique))
            svn_cascade = str(folder_menu.entrycget(svn_index, 'image'))
            git_cascade = str(folder_menu.entrycget(git_index, 'image'))
            self.assertNotIn(svn_cascade, svn_images)
            self.assertNotIn(git_cascade, git_images)
            self.assertNotEqual(svn_cascade, git_cascade)
            with patch('context_menu.native_icons', side_effect=lambda kind, executable=None: fake[kind]):
                file_menu = ContextMenu(root, {}).create(Path('x.txt'), False)
            file_svn_index, _ = submenu_for(root, file_menu, 'SVN 操作')
            file_git_index, _ = submenu_for(root, file_menu, 'GIT 操作')
            self.assertNotEqual(str(file_menu.entrycget(file_svn_index, 'image')), svn_cascade)
            self.assertNotEqual(str(file_menu.entrycget(file_git_index, 'image')), git_cascade)
            folder_menu.destroy(); file_menu.destroy()
        finally:
            root.destroy()

    def test_missing_native_icons_fall_back_to_builtin_icons(self):
        with patch('vcs_icons.find_icon_library', return_value=None):
            self.assertEqual(vcs_icons.native_icons('svn'), {})
            self.assertEqual(vcs_icons.native_icons('git'), {})
        root = tk.Tk(); root.withdraw()
        try:
            with patch('context_menu.native_icons', return_value={}):
                menu = ContextMenu(root, {}).create(Path.cwd(), True)
            svn_index, svn_submenu = submenu_for(root, menu, 'SVN 操作')
            git_index, git_submenu = submenu_for(root, menu, 'GIT 操作')
            svn_images = command_images(svn_submenu)
            git_images = command_images(git_submenu)
            self.assertEqual(len(set(svn_images)), 1)
            self.assertEqual(len(set(git_images)), 1)
            self.assertTrue(svn_images[0])
            self.assertNotEqual(svn_images[0], git_images[0])
            menu.destroy()
        finally:
            root.destroy()


@unittest.skipUnless(os.name == 'nt', 'requires Windows Tortoise resources')
class InstalledTortoiseIconTests(unittest.TestCase):
    def test_extracts_native_icons_from_installed_clients(self):
        checked = 0
        for kind, actions in (('svn', SVN_ACTIONS), ('git', GIT_ACTIONS)):
            if vcs_icons.find_icon_library(kind) is None:
                continue
            checked += 1
            with self.subTest(kind=kind):
                icons = vcs_icons.native_icons(kind)
                resources = vcs_icons.NATIVE_ICON_SETS[kind].action_resources
                pngs = []
                for _, command in actions:
                    self.assertIn(command, icons)
                    self.assertTrue(icons[command].startswith(b'\x89PNG\r\n\x1a\n'))
                    pngs.append(icons[command])
                expected_distinct = len({resources[command] for _, command in actions})
                self.assertEqual(len(set(pngs)), expected_distinct)
                self.assertIn('__file__', icons)
                self.assertIn('__folder__', icons)
                self.assertNotEqual(icons['__file__'], icons['__folder__'])
        if not checked:
            self.skipTest('Tortoise clients are not installed')

    def test_context_menu_uses_installed_native_images(self):
        checked = 0
        root = tk.Tk(); root.withdraw()
        try:
            menu = ContextMenu(root, {}).create(Path.cwd(), True)
            for kind, actions, label in (('svn', SVN_ACTIONS, 'SVN 操作'),
                                         ('git', GIT_ACTIONS, 'GIT 操作')):
                if vcs_icons.find_icon_library(kind) is None:
                    continue
                checked += 1
                with self.subTest(kind=kind):
                    cascade_index, submenu = submenu_for(root, menu, label)
                    images = command_images(submenu)
                    resources = vcs_icons.NATIVE_ICON_SETS[kind].action_resources
                    expected_distinct = len({resources[command] for _, command in actions})
                    self.assertEqual(len(set(images)), expected_distinct)
                    self.assertNotIn(str(menu.entrycget(cascade_index, 'image')), images)
            menu.destroy()
        finally:
            root.destroy()
        if not checked:
            self.skipTest('Tortoise clients are not installed')


if __name__ == '__main__':
    unittest.main(verbosity=2)
