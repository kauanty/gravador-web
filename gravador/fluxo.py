"""Arquivo do fluxo (.fluxo.json) e descrição dos passos gravados."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from . import config
from .erros import ErroRotina

VERSOES = (1, 2)            # 2 = fluxo com campos ligados a colunas do Excel
ACOES = {"clicar", "duplo_clique", "preencher", "selecionar", "tecla", "dialogo"}


def normalizar_url(url: str) -> str:
    """Completa o https:// e remove usuário/senha que estejam embutidos na URL."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    p = urlsplit(url)
    if not p.hostname:
        raise ErroRotina("Endereço do site inválido.")
    return urlunsplit((p.scheme.lower(), p.netloc.rpartition("@")[2], p.path or "/", p.query, p.fragment))


def salvar_fluxo(caminho, url: str, passos: list, espera=None, planilha=None) -> None:
    """Salva a rotina. Senhas e exemplos de campos ligados ao Excel não vão para o arquivo."""
    limpos = [{**p, "valor": None} if p.get("sensivel") or p.get("coluna") else p for p in passos]
    dados = {"versao": 2, "url": url}
    if espera:
        dados["espera"] = int(espera)
    if planilha:
        dados["planilha"] = planilha
    dados["passos"] = limpos
    caminho = Path(caminho)
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporario, caminho)


def ler_fluxo(caminho) -> dict:
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        versao, passos, url = dados["versao"], dados["passos"], str(dados.get("url") or "")
        validos = all(p["acao"] in ACOES and (p["acao"] == "dialogo" or p["alvo"]["seletores"]) for p in passos)
        espera = int(dados.get("espera") or config.ESPERA_ELEMENTO)
        planilha = dados.get("planilha")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise ErroRotina("Este arquivo não é um fluxo válido.") from e
    if versao not in VERSOES or not validos:
        raise ErroRotina("Este fluxo não é compatível com esta versão do programa.")
    return {"url": normalizar_url(url) if url.strip() else "", "passos": passos, "espera": espera,
            "planilha": planilha if isinstance(planilha, dict) else None}


def abrir_fluxo(caminho) -> tuple[str, list]:
    dados = ler_fluxo(caminho)
    return dados["url"], dados["passos"]


def descrever_passo(p: dict) -> str:
    nome = (p.get("alvo") or {}).get("nome", "")
    acao = p["acao"]
    if acao == "preencher":
        if p.get("coluna"):
            texto = f'Preencher "{nome}" com a coluna [{p["coluna"]}]'
        else:
            valor = "••••••" if p.get("sensivel") else p["valor"]
            texto = f'Preencher "{nome}" com "{valor}"'
    elif acao == "selecionar":
        texto = f'Selecionar "{", ".join(p["valor"])}" em "{nome}"'
    elif acao == "tecla":
        texto = f'Pressionar {p["valor"]} em "{nome}"'
    elif acao == "dialogo":
        resposta = "Cancelar" if p["valor"] in (False, None) else "OK"
        texto = f'Responder {resposta} ao aviso "{p["mensagem"][:60]}"'
    else:
        texto = f'{"Clicar duas vezes" if acao == "duplo_clique" else "Clicar"} em "{nome}"'
    return texto + ("  → baixa arquivo" if p.get("baixa_arquivo") else "")


def _mesmo_alvo(a: dict, b: dict) -> bool:
    return (a.get("alvo") or {}).get("seletores") == (b.get("alvo") or {}).get("seletores") \
        and a.get("frame") == b.get("frame")


def acrescentar_passo(passos: list, novo: dict) -> None:
    """Inclui o passo juntando os que representam um único gesto."""
    if novo["acao"] == "preencher" and passos and _mesmo_alvo(passos[-1], novo) \
            and passos[-1]["acao"] in ("clicar", "preencher"):
        passos.pop()          # o clique que só deu foco no campo, ou a digitação anterior
    elif novo["acao"] == "duplo_clique":
        for _ in range(2):
            if passos and passos[-1]["acao"] == "clicar" and _mesmo_alvo(passos[-1], novo):
                passos.pop()
    passos.append(novo)
