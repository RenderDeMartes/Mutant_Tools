"""DVD screensaver: the Mutant Tools logo bouncing around the screen.

Works on any Maya: PySide6 (Maya 2025+) or PySide2 (Maya 2017-2024).
Press any key or click anywhere to close it.
"""
from __future__ import absolute_import, division

import os

try:
    from PySide6 import QtWidgets, QtGui, QtCore
except ImportError:
    from PySide2 import QtWidgets, QtGui, QtCore

# Mutant_Tools/Icons (this file lives in Mutant_Tools/UI/DVD)
FOLDER = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IconsPath = os.path.join(FOLDER, 'Icons')
LOGO = os.path.join(IconsPath, 'LogoWhite03.png')

SPEED = 3          # pixels per frame
SCALE = 0.5        # logo scale
FRAME_MS = 16      # ~60 fps

# Module level reference so the window is not garbage collected once
# run() returns (there is no blocking event loop inside Maya).
_instance = None


def _screen_geometry():
    """Geometry of the screen under the mouse (Qt5 and Qt6)."""
    screen = None
    if hasattr(QtGui.QGuiApplication, 'screenAt'):
        screen = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos())
    if screen is None:
        screen = QtGui.QGuiApplication.primaryScreen()
    return screen.geometry()


def _logo_pixmap():
    pixmap = QtGui.QPixmap(LOGO)
    if pixmap.isNull():
        # Fallback so it still works if the icon is missing
        pixmap = QtGui.QPixmap(300, 120)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setPen(QtGui.QColor('white'))
        font = painter.font()
        font.setPointSize(32)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(pixmap.rect(), QtCore.Qt.AlignCenter, 'MUTANT')
        painter.end()
        return pixmap
    return pixmap.scaledToWidth(int(pixmap.width() * SCALE),
                                QtCore.Qt.SmoothTransformation)


class SquareMoveApp(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super(SquareMoveApp, self).__init__(parent)

        self.setWindowFlags(QtCore.Qt.FramelessWindowHint |
                            QtCore.Qt.WindowStaysOnTopHint |
                            QtCore.Qt.Tool)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setCursor(QtCore.Qt.BlankCursor)

        screen = _screen_geometry()
        self.setGeometry(screen)

        self.pixmap = _logo_pixmap()
        self.pos_x = 0.0
        self.pos_y = 0.0
        self.dx = SPEED
        self.dy = SPEED

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.moveSquare)
        self.timer.start(FRAME_MS)

    # --- animation ---------------------------------------------------
    def moveSquare(self):
        max_x = max(self.width() - self.pixmap.width(), 0)
        max_y = max(self.height() - self.pixmap.height(), 0)

        self.pos_x += self.dx
        self.pos_y += self.dy

        # Clamp + bounce so the logo never gets stuck outside the edges
        if self.pos_x <= 0 or self.pos_x >= max_x:
            self.pos_x = min(max(self.pos_x, 0), max_x)
            self.dx = -self.dx
        if self.pos_y <= 0 or self.pos_y >= max_y:
            self.pos_y = min(max(self.pos_y, 0), max_y)
            self.dy = -self.dy

        self.update()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        # Almost transparent fill so clicks land on this window
        painter.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 1))
        painter.drawPixmap(int(self.pos_x), int(self.pos_y), self.pixmap)
        painter.end()

    # --- close on any input -----------------------------------------
    def keyPressEvent(self, event):
        self.close()

    def mousePressEvent(self, event):
        self.close()

    def closeEvent(self, event):
        global _instance
        self.timer.stop()
        _instance = None
        super(SquareMoveApp, self).closeEvent(event)


def run():
    """Open (or restart) the screensaver."""
    global _instance
    if _instance is not None:
        try:
            _instance.close()
        except RuntimeError:
            pass  # C++ object already deleted
    _instance = SquareMoveApp()
    _instance.show()
    _instance.raise_()
    _instance.activateWindow()
    _instance.setFocus()
    return _instance


if __name__ == "__main__":
    print('DVD')
    run()
