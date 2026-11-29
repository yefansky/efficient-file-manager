"""Verify HTML worker startup under the actual windowed Python executable."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.name == 'nt', 'Windows pythonw test')
class HtmlPythonwQA(unittest.TestCase):
    def test_windowed_parent_starts_html_worker(self):
        root_dir = Path(os.environ['PROTOTYPE_TEST_ROOT'])
        with tempfile.TemporaryDirectory(dir=root_dir) as directory:
            base = Path(directory)
            page = Path(os.environ['HTML_USER_PAGE']) if os.environ.get('HTML_USER_PAGE') else base / 'fixture.html'
            result = base / 'result.json'
            if not os.environ.get('HTML_USER_PAGE'):
                page.write_text('<html><body>preview fixture</body></html>', encoding='utf-8')
            code = r'''import json,sys,time,traceback,tkinter as tk
from pathlib import Path
from interactive_html import InteractiveHtmlHost
out=Path(sys.argv[2]); root=tk.Tk(); root.withdraw(); frame=tk.Frame(root,width=400,height=300); frame.pack(); root.update_idletasks()
ready=[]; errors=[]
host=InteractiveHtmlHost(frame,sys.argv[1],on_ready=lambda:ready.append(True),on_error=errors.append,testing=True)
try:
 host.show(); end=time.monotonic()+25
 while not (ready or errors) and time.monotonic()<end: root.update(); time.sleep(.03)
 status=[]
 if ready and sys.argv[3]=='1':
  end=time.monotonic()+70
  while time.monotonic()<end and not errors:
   values=[];host.evaluate_for_test("document.querySelector('#status')?.textContent || ''",values.append)
   reply_end=time.monotonic()+5
   while not values and time.monotonic()<reply_end: root.update();time.sleep(.03)
   if values and '本体已载入' in str(values[0]): status=values;break
   root.update();time.sleep(.1)
 out.write_text(json.dumps({'ready':bool(ready),'errors':errors,'exitcode':host.process.poll() if host.process else None,'status':status}),encoding='utf-8')
finally: host.close();root.destroy()
'''
            pythonw = str(Path(sys.executable).with_name('pythonw.exe'))
            is_user_page = bool(os.environ.get('HTML_USER_PAGE'))
            process = subprocess.Popen([pythonw, '-c', code, str(page), str(result), '1' if is_user_page else '0'],
                cwd=str(Path(__file__).parent), creationflags=subprocess.CREATE_NO_WINDOW)
            process.wait(timeout=110)
            self.assertTrue(result.exists(), f'windowed host exited {process.returncode} without results')
            output = json.loads(result.read_text(encoding='utf-8'))
            self.assertTrue(output['ready'], output)
            if is_user_page:
                self.assertTrue(output['status'], output)


if __name__ == '__main__':
    unittest.main()
