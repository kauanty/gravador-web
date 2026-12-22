"""Scripts injetados nas páginas (pasta scripts/)."""
from pathlib import Path

_PASTA = Path(__file__).resolve().parent / "scripts"


def _ler(nome: str) -> str:
    return (_PASTA / f"{nome}.js").read_text(encoding="utf-8")


MONITOR = _ler("monitor")                # conta AJAX em andamento
PRONTO = _ler("pronto")                  # página carregada e sem AJAX?
GRAVADOR = _ler("gravador")              # observa cliques e preenchimentos
ESCOLHER = _ler("escolher")              # escolhe o seletor que acha o elemento
PONTO_LIVRE = _ler("ponto_livre")        # ponto do elemento que não está coberto
HTML_MASCARADO = _ler("html_mascarado")  # HTML sem dados para o diagnóstico
