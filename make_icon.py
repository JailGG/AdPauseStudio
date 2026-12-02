"""Рисует иконку приложения в icon.png (нужна для сборки): python make_icon.py"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QGuiApplication

import theme

if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    ok = theme.make_icon_image(512).save("icon.png")
    print("icon.png", "ok" if ok else "ошибка")
    sys.exit(0 if ok else 1)
