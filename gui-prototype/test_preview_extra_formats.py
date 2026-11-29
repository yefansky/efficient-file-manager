import base64
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from preview_registry import PreviewRegistry
from preview_extra_formats import register


class ExtraPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['PROTOTYPE_TEST_ROOT'])
        self.root = Path(self.temp.name)
        self.registry = PreviewRegistry(); register(self.registry)

    def tearDown(self): self.temp.cleanup()

    def check_image(self, path):
        result = self.registry.prepare(path)
        self.assertEqual(result.kind, 'image', result.text)
        self.assertTrue(result.image_png.startswith(b'\x89PNG\r\n\x1a\n'))

    def test_obj_real_vtk_render_and_fbx_clear_fallback(self):
        path = self.root / 'cube.obj'
        path.write_text('v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n', encoding='utf-8')
        self.check_image(path)
        fbx = self.root / 'item.fbx'; fbx.write_bytes(b'fake')
        self.assertIn('暂无', self.registry.prepare(fbx).text)

    def test_gltf_real_render_and_external_escape_rejected(self):
        raw = struct.pack('<9f', 0, 0, 0, 1, 0, 0, 0, 1, 0)
        obj = {'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}],
               'nodes': [{'mesh': 0}], 'meshes': [{'primitives': [{'attributes': {'POSITION': 0}}]}],
               'buffers': [{'uri': 'data:application/octet-stream;base64,' + base64.b64encode(raw).decode(), 'byteLength': len(raw)}],
               'bufferViews': [{'buffer': 0, 'byteOffset': 0, 'byteLength': len(raw)}],
               'accessors': [{'bufferView': 0, 'componentType': 5126, 'count': 3, 'type': 'VEC3',
                              'min': [0,0,0], 'max': [1,1,0]}]}
        path = self.root / 'triangle.gltf'; path.write_text(json.dumps(obj), encoding='utf-8')
        self.check_image(path)
        obj['buffers'][0]['uri'] = '../outside.bin'
        path.write_text(json.dumps(obj), encoding='utf-8')
        self.assertEqual(self.registry.prepare(path).kind, 'text')
        obj['buffers'][0]['uri'] = 'https://example.com/resource.bin'
        path.write_text(json.dumps(obj), encoding='utf-8')
        self.assertIn('远程', self.registry.prepare(path).text)

    def test_xmind_json_legacy_xml_and_freemind_render(self):
        mind = self.root / '图.xmind'
        with zipfile.ZipFile(mind, 'w') as archive:
            archive.writestr('content.json', json.dumps([{'rootTopic': {'title': '根', 'children': {'attached': [{'title': '分支'}]}}}]))
        self.check_image(mind)
        with zipfile.ZipFile(mind, 'w') as archive:
            archive.writestr('content.xml', '<xmap><sheet><topic><title>Root</title><children><topics><topic><title>Child</title></topic></topics></children></topic></sheet></xmap>')
        self.check_image(mind)
        mm = self.root / '图.mm'; mm.write_text('<map><node TEXT="根"><node TEXT="分支"/></node></map>', encoding='utf-8')
        self.check_image(mm)

    def test_malformed_or_cancelled_returns_readable_fallback(self):
        path = self.root / 'bad.mm'; path.write_text('<broken>', encoding='utf-8')
        self.assertEqual(self.registry.prepare(path).kind, 'text')
        path = self.root / 'cube.obj'; path.write_text('v 0 0 0', encoding='utf-8')
        self.assertIn('取消', self.registry.prepare(path, lambda: True).text)

    def test_oversize_model_refuses_before_subprocess(self):
        path = self.root / 'large.obj'
        with path.open('wb') as stream: stream.truncate(32 * 1024 * 1024 + 1)
        with patch('preview_extra_formats.subprocess.Popen') as launch:
            result = self.registry.prepare(path)
        self.assertEqual(result.kind, 'text'); self.assertIn('32 MiB', result.text)
        launch.assert_not_called()

    def test_xmind_zip_bomb_is_not_extracted(self):
        path = self.root / 'bomb.xmind'
        with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('content.json', 'x' * (1024 * 1024))
        self.assertIn('过大', self.registry.prepare(path).text)
