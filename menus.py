# -*- coding: utf-8 -*-
"""
menus.py — Les menus clic droit d'Aura, taillés dans le marbre.

MenuMarbre remplace QMenu partout dans Aura : même utilisation (addAction, addSeparator, addMenu, exec),
mais le fond est une plaque de marbre (noir ou blanc selon le thème) avec un reflet de verre.
"""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QMenu

import theme

RAYON = 14.0


def _rgba(c):
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {c.alpha()})"


def _style():
    return f"""
        QMenu {{ background: transparent; border: none; padding: 7px; color: {_rgba(theme.encre(235))}; }}
        QMenu::item {{ padding: 8px 28px 8px 14px; border-radius: 9px; background: transparent; }}
        QMenu::item:selected {{ background: {_rgba(theme.encre(30))}; color: {_rgba(theme.encre(250))}; }}
        QMenu::item:disabled {{ color: {_rgba(theme.encre(110))}; }}
        QMenu::separator {{ height: 1px; background: {_rgba(theme.encre(26))}; margin: 5px 12px; }}
        QMenu::right-arrow {{ width: 8px; height: 8px; }}
    """


class MenuMarbre(QMenu):
    def __init__(self, *args):
        super().__init__(*args)
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        super().setStyleSheet(_style())

    def setStyleSheet(self, _feuille):
        """Les anciens styles « verre » sont ignorés : le marbre décide."""

    def addMenu(self, *args):
        if args and isinstance(args[0], str):
            sous = MenuMarbre(args[0], self)
            super().addMenu(sous)
            return sous
        return super().addMenu(*args)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        forme = QPainterPath()
        forme.addRoundedRect(r, RAYON, RAYON)
        p.fillPath(forme, theme.fond(250))
        from dock import dessiner_marbre          # ici : dock importe ce fichier
        dessiner_marbre(p, r, forme, self.devicePixelRatioF(), centre=(0.4, 0.35), opacite=0.9)
        reflet = QLinearGradient(r.topLeft(), r.bottomLeft())
        reflet.setColorAt(0.0, theme.reflet(22))
        reflet.setColorAt(0.5, theme.reflet(0))
        p.fillPath(forme, reflet)
        p.setPen(QPen(theme.encre(38), 1))
        p.drawPath(forme)
        p.end()
        super().paintEvent(e)
