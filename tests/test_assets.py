"""图标产物的回归测试。

图标是「生成出来的」文件：改了 icon.svg 忘了跑脚本、或者脚本写坏了，
表现是 exe 上还是旧图标，而且要打包后才发现。这里只校验结构，不校验像素。
"""

import struct
import unittest
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "assets"


class IconTest(unittest.TestCase):
    def test_svg_sources_exist(self):
        for name in ("icon.svg", "icon-small.svg"):
            with self.subTest(name=name):
                self.assertTrue((ASSETS / name).is_file())

    def test_every_size_is_rendered(self):
        for size in (16, 24, 32, 48, 64, 128, 256, 512):
            path = ASSETS / f"icon-{size}.png"
            with self.subTest(size=size):
                self.assertTrue(path.is_file(), f"missing {path.name}")
                # PNG 头 + IHDR 里的宽高必须一致，防止改了尺寸忘了重新生成
                data = path.read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                width, height = struct.unpack(">II", data[16:24])
                self.assertEqual((width, height), (size, size))
                self.assertGreater(len(data), 100)

    def test_ui_icons_are_rendered(self):
        for name in ("copy", "copy-check"):
            with self.subTest(name=name):
                self.assertTrue((ASSETS / "icons" / f"{name}.svg").is_file())
            for size in (16, 32):
                path = ASSETS / "icons" / f"{name}-{size}.png"
                with self.subTest(name=name, size=size):
                    self.assertTrue(path.is_file(), f"missing {path.name}")
                    data = path.read_bytes()
                    self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                    width, height = struct.unpack(">II", data[16:24])
                    self.assertEqual((width, height), (size, size))

    def test_ico_has_the_sizes_windows_asks_for(self):
        data = (ASSETS / "icon.ico").read_bytes()
        reserved, kind, count = struct.unpack("<HHH", data[:6])
        self.assertEqual((reserved, kind), (0, 1), "not a .ico file")
        self.assertGreaterEqual(count, 5, "too few sizes in the .ico")

        sizes = set()
        for index in range(count):
            entry = data[6 + index * 16: 6 + (index + 1) * 16]
            side, _side2, _colors, _res, _planes, _bpp, length, offset = struct.unpack(
                "<BBBBHHII", entry)
            sizes.add(256 if side == 0 else side)
            self.assertGreater(length, 0)
            self.assertLessEqual(offset + length, len(data), "entry points past the file")
        # 任务栏/资源管理器实际会用到的几个尺寸
        self.assertTrue({16, 32, 48, 256} <= sizes, f"sizes found: {sorted(sizes)}")


if __name__ == "__main__":
    unittest.main()
