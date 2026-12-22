"""Nomes dos arquivos baixados."""
import re
from pathlib import Path


def nome_livre(pasta: Path, nome: str) -> Path:
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(" .") or "arquivo"
    destino, n = pasta / nome, 2
    while destino.exists():
        destino = pasta / f"{Path(nome).stem} ({n}){Path(nome).suffix}"
        n += 1
    return destino


def chave_arquivo(nome: str) -> str:
    """Chave para comparar nomes: "Doc.PDF" e "doc" resultam no mesmo arquivo."""
    return re.sub(r"\.(pdf|xlsx?|csv|zip|docx?|txt|xml)$", "", nome.strip().lower())


def ja_baixados(pastas, nome: str, quantidade: int) -> bool:
    """O arquivo da linha já existe em alguma das pastas (execuções anteriores do fluxo)."""
    base = chave_arquivo(nome)
    esperados = {base} | {f"{base} ({n})" for n in range(2, quantidade + 1)}
    existentes = {f.stem.lower() for pasta in pastas if Path(pasta).is_dir()
                  for f in Path(pasta).iterdir() if f.is_file() and f.suffix != ".parcial"}
    return esperados <= existentes
