"""Pastas do app. Tudo fica ao lado do programa, organizado por tipo."""
import shutil
import sys
from pathlib import Path


def _raiz() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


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
SEM_PERMISSAO = not _gravavel(RAIZ)
if SEM_PERMISSAO:                      # ex.: programa dentro de "Arquivos de Programas"
    RAIZ = Path.home() / "Documents" / "GravadorWeb"

FLUXOS = RAIZ / "Fluxos"
PLANILHAS = RAIZ / "Planilhas"
RESULTADOS = RAIZ / "Resultados"
TESTES = RESULTADOS / "Testes"
DIAGNOSTICOS = RAIZ / "Diagnosticos"
RECURSOS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def preparar() -> list[str]:
    """Cria as pastas e traz os fluxos da pasta antiga. Devolve avisos para mostrar."""
    avisos = []
    primeira_vez = not FLUXOS.exists()
    for pasta in (FLUXOS, PLANILHAS, RESULTADOS, DIAGNOSTICOS):
        pasta.mkdir(parents=True, exist_ok=True)
    antiga = Path.home() / "GravadorWeb"
    if primeira_vez and antiga.is_dir() and antiga.resolve() != RAIZ.resolve():
        copiados = 0
        for arquivo in antiga.glob("*.fluxo.json"):
            if not (FLUXOS / arquivo.name).exists():
                shutil.copy2(arquivo, FLUXOS / arquivo.name)
                copiados += 1
        if copiados:
            avisos.append(f"{copiados} fluxo(s) trazido(s) da pasta antiga {antiga}. Os originais continuam lá.")
    if SEM_PERMISSAO:
        avisos.append(f"A pasta do programa não permite salvar arquivos. Usando {RAIZ}.")
    return avisos


def relativo(caminho) -> str:
    """Guarda caminhos dentro da pasta do app de forma relativa: o app pode mudar de lugar."""
    caminho = Path(caminho).resolve()
    try:
        return caminho.relative_to(RAIZ.resolve()).as_posix()
    except ValueError:
        return str(caminho)


def resolver(texto) -> Path:
    caminho = Path(texto)
    return caminho if caminho.is_absolute() else RAIZ / caminho
