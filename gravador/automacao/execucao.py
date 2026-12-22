"""Execução: uma vez (Repetir) ou uma vez por linha do Excel, com log e retomada."""
from __future__ import annotations

import csv
import ctypes
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

from ..arquivos import ja_baixados
from ..erros import ErroPasso, ErroRotina, ErroSite
from .acoes import nova_pagina, rodar_passos
from .sessao import Sessao


def repetir(sessao: Sessao, passos: list) -> list[Path]:
    """Refaz todos os passos uma vez. Em caso de falha, gera o pacote de diagnóstico."""
    arquivos: list[Path] = []
    with sessao as s:
        respostas = nova_pagina(s)
        s.abrir_site()
        rodar_passos(s, passos, respostas, arquivos)
        s.pagina.wait_for_timeout(1500)       # deixa a pessoa ver o resultado
    return arquivos


def executar_linhas(sessao: Sessao, linhas: list[dict], anteriores=()) -> dict:
    """Roda a rotina para cada linha, voltando ao site inicial. Erro em uma linha não para as outras.

    anteriores: pastas de execuções passadas do mesmo fluxo; o que já foi feito nelas é pulado.
    """
    total = {"ok": 0, "erro": 0, "pulada": 0}
    sem_abrir = diagnosticos = 0
    pastas = [*anteriores, sessao.pasta]
    controle = sessao.pasta / "concluidas.json"
    feitas, desta = _ler_concluidas(anteriores), set()
    _impedir_suspensao(True)
    try:
        with sessao as s, open(s.pasta / "log.csv", "w",
                               newline="", encoding="utf-8-sig") as arq:
            log = csv.writer(arq, delimiter=";")
            log.writerow(["Data e hora", "Linha", "Arquivo", "Situação", "Mensagem"])

            def registrar(item, situacao, mensagem=""):
                log.writerow([f"{datetime.now():%d/%m/%Y %H:%M:%S}", item["linha"], item["arquivo"],
                              situacao, mensagem])
                arq.flush()
                rotulo = f'Linha {item["linha"]}' + (f' ({item["arquivo"]})' if item["arquivo"] else "")
                s.avisar("log", f"{rotulo}: {situacao}" + (f" - {mensagem}" if mensagem else ""))

            respostas = nova_pagina(s)
            for n, item in enumerate(linhas):
                s.verificar_cancelamento()
                s.avisar("progresso", (n, len(linhas)))
                if concluida(pastas, item, feitas):
                    total["pulada"] += 1
                    registrar(item, "Já concluída")
                    continue
                if item["erro"]:
                    total["erro"] += 1
                    registrar(item, "ERRO", item["erro"])
                    continue
                arquivos: list[Path] = []
                try:
                    s.abrir_site()
                    sem_abrir = 0
                    rodar_passos(s, item["passos"], respostas, arquivos, item["arquivo"], diagnosticos < 3)
                except ErroSite as e:
                    total["erro"] += 1
                    sem_abrir += 1
                    registrar(item, "ERRO", " ".join(str(e).split()))
                    if sem_abrir == 3:
                        raise ErroRotina("O site não abriu em 3 linhas seguidas, então parei. Quando ele voltar, "
                                         "execute de novo: as linhas concluídas serão puladas.") from e
                except ErroPasso as e:
                    _apagar(arquivos)         # linha incompleta não pode contar como concluída
                    total["erro"] += 1
                    diagnosticos += 1
                    registrar(item, "ERRO", e.resumo)
                except BaseException as e:
                    _apagar(arquivos)
                    registrar(item, "Interrompida", " ".join(str(e).split()))
                    raise
                else:
                    total["ok"] += 1
                    if not arquivos:
                        feitas.add(_chave(item))
                        desta.add(_chave(item))
                        controle.write_text(json.dumps(sorted(desta)), encoding="utf-8")
                    registrar(item, "OK")
            s.avisar("progresso", (len(linhas), len(linhas)))
    finally:
        _impedir_suspensao(False)
    return total


def concluida(pastas, item: dict, feitas=None) -> bool:
    if item["passos"] is None:
        return False
    downloads = sum(bool(p.get("baixa_arquivo")) for p in item["passos"])
    if downloads:
        return ja_baixados(pastas, item["arquivo"], downloads)
    return _chave(item) in (_ler_concluidas(pastas) if feitas is None else feitas)


def _chave(item) -> str:
    dados = [item["linha"], [[p["acao"], p.get("valor"), p.get("alvo")]
                             for p in item["passos"] if not p.get("sensivel")]]
    return hashlib.sha256(json.dumps(dados, sort_keys=True).encode()).hexdigest()


def _ler_concluidas(pastas) -> set:
    feitas: set = set()
    for pasta in pastas:
        try:
            feitas.update(json.loads((Path(pasta) / "concluidas.json").read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            raise ErroRotina(f"Não consegui ler {Path(pasta).name}/concluidas.json, que guarda as linhas prontas.") from e
    return feitas


def _apagar(arquivos) -> None:
    for a in arquivos:
        a.unlink(missing_ok=True)


def _impedir_suspensao(ligar: bool) -> None:
    """No Windows, evita que o computador suspenda sozinho durante a execução."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000001 if ligar else 0x80000000))
