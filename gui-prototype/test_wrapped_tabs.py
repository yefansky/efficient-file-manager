import tkinter as tk
import unittest

from app import configure_workspace_style
from wrapped_tabs import WrappedTabs
from zoom import ZoomController


class WrappedTabsTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry('460x480+10000+10000')
        configure_workspace_style(self.root)
        self.bar = WrappedTabs(self.root, style='File.TNotebook')
        self.bar.pack(fill='x')
        self.labels = ['★ 收藏目录', '项目目录', '另一个长目录名称', 'fourth', '非常长的目录名称' * 7]
        for label in self.labels:
            self.bar.add(tk.Frame(self.bar), text=label)
        self.root.update()

    def tearDown(self):
        self.root.destroy()

    def test_resize_zoom_and_very_long_title_remain_readable(self):
        def check():
            self.root.update()
            boxes = self.bar._boxes
            self.assertEqual(len(boxes), len(self.labels))
            self.assertGreater(len(set(box[1] for box in boxes)), 1)
            self.assertTrue(all(x >= 0 and x + width <= self.bar.winfo_width() for x, _, width, _ in boxes))
            texts = [self.bar.itemcget(item, 'text').replace('\n', '') for item in self.bar.find_all()
                     if self.bar.type(item) == 'text']
            self.assertEqual(texts, self.labels)
        check()
        self.root.geometry('280x480+10000+10000'); check()
        zoom = ZoomController(self.root)
        zoom.set(200, persist=False); check()
        zoom.set(100, persist=False); check()
        zoom.close()

    def test_scroll_hit_testing_selection_and_reorder(self):
        for i in range(20):
            self.bar.add(tk.Frame(self.bar), text='标签' + str(i))
        self.root.update()
        self.assertTrue(self.bar._scrollbar.winfo_ismapped())
        self.assertLessEqual(self.bar.winfo_height(), max(100, self.root.winfo_height() // 3))
        self.bar.select(len(self.bar.tabs()) - 1)
        self.root.update()
        x, y, width, height = self.bar.bbox(len(self.bar.tabs()) - 1)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(y + height, self.bar.winfo_height())
        self.assertEqual(self.bar.index(f'@{int(x+width/2)},{int(y+height/2)}'), len(self.bar.tabs()) - 1)
        selected = self.bar.select()
        self.bar.insert(0, selected)
        self.root.update()
        self.assertEqual(self.bar.tabs()[0], selected)
        self.assertEqual(self.bar.select(), selected)

    def test_click_on_second_row_selects_target(self):
        target = next(i for i, box in enumerate(self.bar._boxes) if box[1] > 0)
        x, y, width, height = self.bar.bbox(target)
        changes = []
        self.bar.on_select = lambda: changes.append(self.bar.select())
        self.bar.event_generate('<ButtonPress-1>', x=int(x + width / 2), y=int(y + height / 2))
        self.root.update()
        self.assertEqual(self.bar.select(), self.bar.tabs()[target])
        self.assertEqual(changes, [self.bar.tabs()[target]])


if __name__ == '__main__': unittest.main()
