"""Pastas do app. Os dados ficam todos numa pasta "Dados", ao lado do programa."""
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path


def _raiz() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]          # pasta do app.py


def _gravavel(pasta: Path) -> bool:
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        teste = pasta / ".teste_escrita"
        teste.write_text("ok")
        teste.unlink()
        return True
    except OSError:
        return False


RAIZ = _raiz()
ICONE = Path(__file__).resolve().parent / "icone.png"
DADOS = RAIZ / "Dados"
SEM_PERMISSAO = not _gravavel(DADOS)
if SEM_PERMISSAO:                      # ex.: programa dentro de "Arquivos de Programas"
    DADOS = Path.home() / "Documents" / "GravadorWeb"

FLUXOS = DADOS / "Fluxos"
PLANILHAS = DADOS / "Planilhas"
RESULTADOS = DADOS / "Resultados"
_PASTAS = (FLUXOS, PLANILHAS, RESULTADOS)


def preparar() -> list[str]:
    """Cria as pastas e traz dados de versões anteriores. Devolve avisos para mostrar."""
    avisos = []
    primeira_vez = not FLUXOS.exists()
    # Versão anterior: as pastas ficavam soltas ao lado do programa
    movidas = []
    for pasta in _PASTAS:
        antiga = RAIZ / pasta.name
        if antiga.is_dir() and not pasta.exists() and antiga.resolve() != pasta.resolve():
            pasta.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(antiga), str(pasta))
            movidas.append(pasta.name)
    if movidas:
        avisos.append(f"Pastas {', '.join(movidas)} movidas para {DADOS}.")
    for pasta in _PASTAS:
        pasta.mkdir(parents=True, exist_ok=True)
    # Primeira versão: fluxos na pasta do usuário
    antiga = Path.home() / "GravadorWeb"
    if primeira_vez and not movidas and antiga.is_dir() and antiga.resolve() != DADOS.resolve():
        copiados = 0
        for arquivo in antiga.glob("*.fluxo.json"):
            if not (FLUXOS / arquivo.name).exists():
                shutil.copy2(arquivo, FLUXOS / arquivo.name)
                copiados += 1
        if copiados:
            avisos.append(f"{copiados} fluxo(s) trazido(s) de {antiga}. Os originais continuam lá.")
    if SEM_PERMISSAO:
        avisos.append(f"A pasta do programa não permite salvar arquivos. Usando {DADOS}.")
    return avisos


def _seguro(nome: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(" .") or "Fluxo"


def pasta_da_execucao(fluxo: str) -> Path:
    """Pasta nova para uma execução: Resultados/20261222_123500_ARCD (criada quando for usada)."""
    return RESULTADOS / f"{datetime.now():%Y%m%d_%H%M%S}_{_seguro(fluxo)}"


def execucoes_anteriores(fluxo: str) -> list[Path]:
    padrao = re.compile(r"\d{8}_\d{6}_" + re.escape(_seguro(fluxo)))
    if not RESULTADOS.is_dir():
        return []
    return sorted(p for p in RESULTADOS.iterdir() if p.is_dir() and padrao.fullmatch(p.name))


def relativo(caminho) -> str:
    """Caminhos dentro de Dados ficam relativos: o app pode mudar de lugar."""
    caminho = Path(caminho).resolve()
    try:
        return caminho.relative_to(DADOS.resolve()).as_posix()
    except ValueError:
        return str(caminho)


def resolver(texto) -> Path:
    caminho = Path(texto)
    return caminho if caminho.is_absolute() else DADOS / caminho
