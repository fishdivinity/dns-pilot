"""把 SVG 渲染成程序用的位图。

改图标只需要编辑 SVG，然后跑：

    python scripts/build_icon.py

产物（都在 assets/ 下）：

    icon-16.png … icon-512.png   各尺寸 PNG，README 与界面用 256 那张
    icon.ico                     多尺寸 Windows 图标，给 exe 和窗口用
    icons/copy-16.png …          界面里的小图标，见 UI_ICONS

只依赖 PyQt6（本来就是运行依赖），不引入 cairosvg / Pillow 之类的构建期工具。
"""

import os
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QBuffer, QByteArray, QSize, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
SVG = os.path.join(ASSETS, "icon.svg")
# 16/24/32 用简化版：细节在这么小的格子里会糊成一团，必须换一张图而不是缩大图
SVG_SMALL = os.path.join(ASSETS, "icon-small.svg")
SMALL_MAX = 32

# 16/24/32 是资源管理器与任务栏的小尺寸，48 以上用于大图标视图与 README
PNG_SIZES = (16, 24, 32, 48, 64, 128, 256, 512)
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)

# 界面小图标（lucide 的 SVG 源在 assets/icons/）。颜色在生成时固化：
# 和界面次要文字用同一个灰，深浅两套主题下都够清楚——从主题里取，不另写一份。
sys.path.insert(0, ROOT)
from dnsmanager.theme import MUTED  # noqa: E402

UI_ICON_COLOR = MUTED
UI_ICON_SIZES = (16, 32)
UI_ICONS = ("copy", "copy-check")


def render(renderer: QSvgRenderer, size: int) -> QImage:
    """按目标尺寸直接渲染，而不是放大位图——小尺寸才不会糊。"""
    image = QImage(QSize(size, size), QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter)
    painter.end()
    return image


def write_ico(path: str, images: list[tuple[int, QImage]]) -> None:
    """手写 ICO：每个尺寸存一张 PNG 数据。

    不用 Qt 的 ico 写入器，是因为它只存单一图像，做不出「一套尺寸」；
    Windows 从 Vista 起支持 ICO 里的 PNG 负载，这是标准做法。
    """
    payloads = []
    for size, image in images:
        # QImage 存 PNG 需要先落到内存设备
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        buffer.close()
        payloads.append((size, bytes(data)))

    header = struct.pack("<HHH", 0, 1, len(payloads))  # reserved, type=icon, count
    offset = 6 + 16 * len(payloads)
    entries = b""
    for size, png in payloads:
        side = 0 if size >= 256 else size  # ICO 里 256 用 0 表示
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    with open(path, "wb") as fh:
        fh.write(header + entries + b"".join(png for _size, png in payloads))


def tinted_svg(name: str) -> QSvgRenderer:
    """读界面小图标的 SVG，把 currentColor 换成实际颜色。

    Qt 不认识 currentColor，原样渲染会画成黑色，深色主题下就看不见了。
    """
    path = os.path.join(ASSETS, "icons", name + ".svg")
    with open(path, encoding="utf-8") as fh:
        svg = fh.read().replace("currentColor", UI_ICON_COLOR)
    return QSvgRenderer(QByteArray(svg.encode("utf-8")))


def main() -> int:
    big = QSvgRenderer(SVG)
    small = QSvgRenderer(SVG_SMALL)
    if not big.isValid():
        print(f"cannot read {SVG}", file=sys.stderr)
        return 1
    if not small.isValid():
        print(f"cannot read {SVG_SMALL}", file=sys.stderr)
        return 1

    def pick(size: int) -> QSvgRenderer:
        return small if size <= SMALL_MAX else big

    for size in PNG_SIZES:
        path = os.path.join(ASSETS, f"icon-{size}.png")
        if not render(pick(size), size).save(path, "PNG"):
            print(f"failed to write {path}", file=sys.stderr)
            return 1
        print(f"wrote {os.path.relpath(path, ROOT)}")

    ico = os.path.join(ASSETS, "icon.ico")
    write_ico(ico, [(size, render(pick(size), size)) for size in ICO_SIZES])
    print(f"wrote {os.path.relpath(ico, ROOT)} ({os.path.getsize(ico)} bytes)")

    for name in UI_ICONS:
        renderer = tinted_svg(name)
        if not renderer.isValid():
            print(f"cannot read assets/icons/{name}.svg", file=sys.stderr)
            return 1
        for size in UI_ICON_SIZES:
            path = os.path.join(ASSETS, "icons", f"{name}-{size}.png")
            if not render(renderer, size).save(path, "PNG"):
                print(f"failed to write {path}", file=sys.stderr)
                return 1
            print(f"wrote {os.path.relpath(path, ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
