"""Cores que funcionam no tema claro e no escuro do sistema."""
from PySide6.QtGui import QPalette

_CORES = {"erro": ("#b42318", "#ff8a80"), "ok": ("#166534", "#81c995")}


def escuro(widget) -> bool:
    return widget.palette().color(QPalette.ColorRole.Window).lightness() < 128


def colorir(rotulo, tipo=None) -> None:
    """Pinta um texto de aviso; sem tipo, volta à cor padrão do sistema."""
    rotulo.setStyleSheet(f"color: {_CORES[tipo][escuro(rotulo)]}" if tipo else "")
