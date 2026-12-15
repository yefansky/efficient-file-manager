"""Native TortoiseSVN icon extraction and context-menu icon wiring."""
import io
import os
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import patch

from context_menu import ContextMenu, SVN_ACTIONS
import vcs_icons


def submenu_for(root, menu, label):
    for index in range(menu.index('end') + 1):
        if menu.type(index) == 'cascade' and menu.entrycget(index, 'label') == label:
            return index, root.nametowidget(menu.entrycget(index, 'menu'))
    raise AssertionError(f'missing submenu: {label}')


def command_images(submenu):
    return [str(submenu.entrycget(i, 'image')) for i in range(submenu.index('end') + 1)
            if submenu.type(i) == 'command']


class VcsIconMappingTests(unittest.TestCase):
    def test_every_svn_action_has_its_own_icon_resource(self):
        commands = [command for _, command in SVN_ACTIONS]
        self.assertTrue(set(commands) <= set(vcs_icons.SVN_ACTION_ICON_RESOURCES))
        resources = [vcs_icons.SVN_ACTION_ICON_RESOURCES[command] for command in commands]
        self.assertEqual(len(resources), len(set(resources)))
        self.assertNotEqual(vcs_icons.SVN_MENU_ICON_RESOURCES['__file__'],
                            vcs_icons.SVN_MENU_ICON_RESOURCES['__folder__'])

    def test_menu_uses_one_native_image_per_svn_action(self):
        from PIL import Image
        def png(color):
            output = io.BytesIO()
            Image.new('RGBA', (16, 16), color).save(output, 'PNG')
            return output.getvalue()
        fake = {command: png((index * 9 % 256, 32, 64, 255))
                for index, (_, command) in enumerate(SVN_ACTIONS)}
        fake['__file__'] = png((200, 0, 0, 255))
        fake['__folder__'] = png((0, 200, 0, 255))
        root = tk.Tk(); root.withdraw()
        try:
            with patch('context_menu.svn_native_icons', return_value=fake):
                folder_menu = ContextMenu(root, {}).create(Path.cwd(), True)
            cascade_index, submenu = submenu_for(root, folder_menu, 'SVN 操作')
            images = command_images(submenu)
            self.assertEqual(len(images), len(SVN_ACTIONS))
            self.assertEqual(len(set(images)), len(SVN_ACTIONS))
            folder_cascade = str(folder_menu.entrycget(cascade_index, 'image'))
            self.assertNotIn(folder_cascade, images)
            with patch('context_menu.svn_native_icons', return_value=fake):
                file_menu = ContextMenu(root, {}).create(Path('x.txt'), False)
            file_cascade_index, _ = submenu_for(root, file_menu, 'SVN 操作')
            file_cascade = str(file_menu.entrycget(file_cascade_index, 'image'))
            self.assertNotEqual(file_cascade, folder_cascade)
            with patch('context_menu.svn_native_icons', return_value=fake):
                _git_cascade_index, git_submenu = submenu_for(root, folder_menu, 'GIT 操作')
            git_images = command_images(git_submenu)
            self.assertEqual(len(set(git_images)), 1)
            self.assertNotIn(git_images[0], images)
            folder_menu.destroy(); file_menu.destroy()
        finally:
            root.destroy()

    def test_missing_native_icons_fall_back_to_builtin_icons(self):
        with patch('vcs_icons.find_svn_icon_library', return_value=None):
            self.assertEqual(vcs_icons.svn_native_icons(), {})
        root = tk.Tk(); root.withdraw()
        try:
            with patch('context_menu.svn_native_icons', return_value={}):
                menu = ContextMenu(root, {}).create(Path.cwd(), True)
            _index, submenu = submenu_for(root, menu, 'SVN 操作')
            images = command_images(submenu)
            self.assertEqual(len(images), len(SVN_ACTIONS))
            self.assertEqual(len(set(images)), 1)
            self.assertTrue(images[0])
            menu.destroy()
        finally:
            root.destroy()


@unittest.skipUnless(os.name == 'nt', 'requires Windows TortoiseSVN resources')
class InstalledTortoiseIconTests(unittest.TestCase):
    def test_extracts_distinct_native_icons_from_installed_client(self):
        if vcs_icons.find_svn_icon_library() is None:
            self.skipTest('TortoiseSVN is not installed')
        icons = vcs_icons.svn_native_icons()
        pngs = []
        for _, command in SVN_ACTIONS:
            self.assertIn(command, icons)
            self.assertTrue(icons[command].startswith(b'\x89PNG\r\n\x1a\n'))
            pngs.append(icons[command])
        self.assertEqual(len(set(pngs)), len(pngs))
        self.assertIn('__file__', icons)
        self.assertIn('__folder__', icons)
        self.assertNotIn(icons['__folder__'], pngs)
        self.assertNotEqual(icons['__file__'], icons['__folder__'])

    def test_context_menu_uses_installed_native_svn_images(self):
        if vcs_icons.find_svn_icon_library() is None:
            self.skipTest('TortoiseSVN is not installed')
        root = tk.Tk(); root.withdraw()
        try:
            menu = ContextMenu(root, {}).create(Path.cwd(), True)
            cascade_index, submenu = submenu_for(root, menu, 'SVN 操作')
            images = command_images(submenu)
            self.assertEqual(len(set(images)), len(SVN_ACTIONS))
            self.assertNotIn(str(menu.entrycget(cascade_index, 'image')), images)
            menu.destroy()
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main(verbosity=2)
