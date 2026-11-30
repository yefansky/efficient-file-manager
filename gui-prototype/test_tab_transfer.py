from test_gui_session import GuiSessionTests, pump

class TabTransferTests(GuiSessionTests):
    def test_reorder_move_copy_and_restore(self):
        app = self.start()
        pump(self.root, lambda: app.left.current_path is not None and app.right.current_path is not None)
        second = self.left / '第二'; second.mkdir()
        app.left.new_tab(second)
        pump(self.root, lambda: app.left.current_path == second)
        app.left.tab_states[0]['name'] = '别名'; app.left.tab_states[0]['pinned'] = True
        original = app.left.tab_states[0]['id']
        app.left.transfer_tab(0, target=app.left, position=2)
        self.assertEqual(app.left.tab_states[1]['id'], original)
        self.assertEqual(app.left.tab_index, 0)
        app.left.transfer_tab(1, copy=True)
        pump(self.root, lambda: app.right.current_path == self.left)
        self.assertEqual(app.right.tab_states[-1]['name'], '别名')
        self.assertTrue(app.right.tab_states[-1]['pinned'])
        self.assertNotEqual(app.right.tab_states[-1]['id'], original)
        app.left.transfer_tab(1, target=app.right, position=0)
        pump(self.root, lambda: app.right.current_path == self.left)
        self.assertEqual(app.right.tab_states[0]['id'], original)
        self.assertEqual(len(app.left.tab_states), 1)
        app.left.transfer_tab(0, target=app.right)
        self.assertEqual(len(app.left.tab_states), 1)
        app.right.transfer_tab(0, target=app.left)
        pump(self.root, lambda: app.left.current_path == self.left)
        app.save_session(); app.close()
        app = self.start()
        pump(self.root, lambda: app.left.current_path is not None and app.right.current_path is not None)
        self.assertEqual(app.left.tab_states[-1]['name'], '别名')
        self.assertTrue(app.left.tab_states[-1]['pinned'])
