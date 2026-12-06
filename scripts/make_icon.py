"""Draw the CryoSpace icon: a white ice crystal on an icy-blue tile.

    python scripts/make_icon.py

Writes src/cryospace/gui/icons/cryospace.ico (16 to 256 px, each size drawn on its own so
the small ones stay crisp) and cryospace.png (256 px).
"""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

OUT = Path(__file__).resolve().parent.parent / "src" / "cryospace" / "gui" / "icons"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
TOP, BOTTOM = QColor("#7DD3FC"), QColor("#1D4ED8")  # ice blue down to the app's primary blue
EDGE = QColor(255, 255, 255, 70)
WHITE = QColor("#FFFFFF")


def _point(cx: float, cy: float, radius: float, degrees: float) -> QPointF:
    a = math.radians(degrees)
    return QPointF(cx + radius * math.cos(a), cy + radius * math.sin(a))


def draw(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # The tile.
    inset = size * 0.03
    tile = QRectF(inset, inset, size - 2 * inset, size - 2 * inset)
    corner = size * 0.22
    gradient = QLinearGradient(0, 0, size * 0.6, size)
    gradient.setColorAt(0.0, TOP)
    gradient.setColorAt(1.0, BOTTOM)
    path = QPainterPath()
    path.addRoundedRect(tile, corner, corner)
    p.fillPath(path, gradient)
    if size >= 48:
        p.setPen(QPen(EDGE, size * 0.012))
        p.drawPath(path)

    # The crystal: six arms; bigger sizes get one or two pairs of side branches.
    cx = cy = size / 2
    arm = size * 0.34
    width = max(1.6, size * (0.085 if size <= 24 else 0.06 if size < 128 else 0.05))
    pen = QPen(WHITE, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    branches = [] if size < 24 else [(0.62, 0.30)] if size < 64 else [(0.42, 0.24), (0.70, 0.30)]
    for k in range(6):
        angle = -90 + 60 * k
        p.drawLine(QPointF(cx, cy), _point(cx, cy, arm, angle))
        for along, length in branches:
            base = _point(cx, cy, arm * along, angle)
            for side in (-60, 60):
                p.drawLine(base, _point(base.x(), base.y(), arm * length, angle + side))
    if size >= 64:  # a small hexagon of ice in the middle
        hexagon = QPainterPath()
        hexagon.moveTo(_point(cx, cy, arm * 0.22, -90))
        for k in range(1, 6):
            hexagon.lineTo(_point(cx, cy, arm * 0.22, -90 + 60 * k))
        hexagon.closeSubpath()
        p.fillPath(hexagon, TOP)
        p.drawPath(hexagon)
    p.end()
    return image


def _pil(image: QImage):  # type: ignore[no-untyped-def]
    import io

    from PIL import Image

    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")  # type: ignore[call-overload]  # the stub wants bytes
    return Image.open(io.BytesIO(bytes(buffer.data().data()))).convert("RGBA")


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    OUT.mkdir(parents=True, exist_ok=True)
    images = {size: _pil(draw(size)) for size in SIZES}
    big = images[256]
    big.save(OUT / "cryospace.png")
    big.save(
        OUT / "cryospace.ico",
        format="ICO",
        sizes=[(s, s) for s in SIZES],
        append_images=[images[s] for s in SIZES if s != 256],
    )
    print(f"wrote cryospace.ico ({len(SIZES)} sizes) and cryospace.png to {OUT}")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
