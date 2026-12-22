"""Repetição de cada passo: localizar o elemento, esperar a tela e agir."""
from __future__ import annotations

import json
import re
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as ErroPlaywright
from playwright.sync_api import TimeoutError as TempoEsgotado

from .. import config
from ..arquivos import nome_livre
from ..erros import ErroFatal, ErroPasso, ErroRotina
from ..fluxo import descrever_passo
from . import js
from .sessao import Sessao


def nova_pagina(s: Sessao) -> list:
    """Abre a página e devolve a lista de respostas esperadas para os avisos do site."""
    s.pagina = s.contexto.new_page()
    respostas: list = []

    def ao_abrir_dialogo(d):
        if d.type == "beforeunload":
            return d.accept()
        esperado = respostas.pop(0) if respostas else None
        if esperado is None:
            s.avisar("log", f'Aviso inesperado do site: "{d.message}"')
            aceitar, texto = d.type == "alert", None
        else:
            aceitar = esperado["valor"] not in (False, None)
            texto = esperado["valor"] if isinstance(esperado["valor"], str) else None
        if aceitar:
            d.accept(texto) if texto is not None else d.accept()
        else:
            d.dismiss()

    s.pagina.on("dialog", ao_abrir_dialogo)
    s.pagina.on("download", lambda _: s._carregando.clear())   # um download não vira página
    return respostas


def rodar_passos(s: Sessao, passos, respostas, arquivos, nome=None, diagnosticar=True) -> None:
    for i, passo in enumerate(passos):
        s.verificar_cancelamento()
        s.avisar("andamento", i)
        if passo["acao"] == "dialogo":
            continue                          # já respondido durante o passo que o abriu
        respostas[:] = _dialogos_seguintes(passos, i)
        try:
            _esperar_pronto(s)
            if passo.get("baixa_arquivo"):
                with s.pagina.expect_download(timeout=config.ESPERA_DOWNLOAD * 1000) as d:
                    _executar(s, passo)
                arquivos.append(s.salvar_download(d.value, nome))
            else:
                _executar(s, passo)
        except OSError as e:
            raise ErroFatal(f"Não consegui salvar o arquivo na pasta: {e}") from e
        except (ErroPlaywright, ErroRotina) as e:
            s.verificar_cancelamento()
            if s.pagina.is_closed() or not s.navegador.is_connected():
                raise ErroFatal("O navegador foi fechado antes do fim da rotina.") from e
            motivo = "O arquivo esperado não foi baixado." \
                if isinstance(e, TempoEsgotado) and passo.get("baixa_arquivo") else str(e).splitlines()[0]
            pacote = _diagnostico(s, passos, i, str(e)) if diagnosticar else None
            raise ErroPasso(f"Falhou no passo {i + 1}: {descrever_passo(passo)}\n\n{motivo}", pacote) from e
    _esperar_pronto(s)


def _dialogos_seguintes(passos, i) -> list:
    saida = []
    for p in passos[i + 1:]:
        if p["acao"] != "dialogo":
            break
        saida.append(p)
    return saida


def _esperar_pronto(s: Sessao) -> None:
    """Espera navegação, carregamento e AJAX terminarem e a tela ficar parada por um instante."""
    limite, estaveis = time.monotonic() + config.ESPERA_AJAX, 0
    while estaveis < 2:
        s.verificar_cancelamento()
        if time.monotonic() > limite:
            s.avisar("log", "A tela continua carregando; seguindo mesmo assim.")
            return
        pronto = not s.navegando()
        if pronto:
            try:
                pronto = all(q.evaluate(js.PRONTO) for q in s.pagina.frames if q.url != "about:blank")
            except ErroPlaywright:
                if s.pagina.is_closed():
                    raise
                pronto = False                # a página trocou no meio da consulta
        estaveis = estaveis + 1 if pronto else 0
        s.pagina.wait_for_timeout(50)


def _achar_frame(s: Sessao, info):
    if not info:
        return s.pagina.main_frame
    filhos = s.pagina.frames[1:]
    if info["nome"]:
        for q in filhos:
            if q.name == info["nome"]:
                return q
    iguais = [q for q in filhos if urlsplit(q.url).path == info["caminho"]]
    if len(iguais) == 1:
        return iguais[0]
    todos = s.pagina.frames
    return todos[info["indice"]] if info["indice"] < len(todos) and todos[info["indice"]] in iguais else None


def _tentar_achar(quadro, alvo):
    """Primeiro seletor que aponta para exatamente um elemento visível e do tipo certo (uma ida à página)."""
    i = quadro.evaluate(js.ESCOLHER, [alvo["seletores"], alvo["tag"], alvo.get("texto", "")])
    if i < 0:
        return None
    sel = alvo["seletores"][i]
    return quadro.locator(f'{sel["tipo"]}={sel["valor"]}').locator("visible=true").first


def _localizar(s: Sessao, passo: dict):
    limite = time.monotonic() + s.espera
    while time.monotonic() < limite:
        s.verificar_cancelamento()
        try:
            quadro = _achar_frame(s, passo.get("frame"))
            if quadro:
                achado = _tentar_achar(quadro, passo["alvo"])
                if achado:
                    return achado
                for pai in passo.get("menu") or []:      # abre o submenu passando o mouse
                    item = _tentar_achar(quadro, pai)
                    if item:
                        item.hover(timeout=2000)
                        s.pagina.wait_for_timeout(150)
                if passo.get("menu"):
                    achado = _tentar_achar(quadro, passo["alvo"])
                    if achado:
                        return achado
        except ErroPlaywright:
            if s.pagina.is_closed():
                raise
        s.pagina.wait_for_timeout(100)
    raise ErroRotina(f'Não encontrei "{passo["alvo"]["nome"]}" na tela em {s.espera} segundos.')


def _clicar(s: Sessao, el, duplo=False) -> None:
    """Clica uma única vez, contornando elementos cobertos pela célula ao lado.

    As tentativas usam trial=True, que só verifica se dá para clicar. O clique de verdade acontece
    uma vez e nunca é repetido: a resposta pode demorar, e repetir enviaria a ação em dobro.
    Uma cobertura vinda de outra parte da tela (ex.: "Carregando...") é aguardada, não contornada.
    """
    limite = time.monotonic() + s.espera
    clicar = el.dblclick if duplo else el.click
    opcoes = {}
    while True:
        s.verificar_cancelamento()
        try:
            clicar(trial=True, timeout=min(1000, s.espera * 1000), **opcoes)
            break
        except TempoEsgotado as e:
            if time.monotonic() > limite:
                raise
            opcoes = {}
            if "intercepts pointer events" in str(e):
                situacao = el.evaluate(js.PONTO_LIVRE)
                if situacao["ponto"]:
                    opcoes = {"position": situacao["ponto"]}
                elif situacao["vizinho"] and not duplo:
                    el.evaluate("e => e.click()")        # totalmente coberto pela célula ao lado
                    return
    try:
        clicar(timeout=config.ESPERA_RESPOSTA * 1000, **opcoes)
    except TempoEsgotado as e:
        if "performing" not in str(e):
            raise                                        # não chegou a clicar
        s.avisar("log", "O site está demorando para responder ao clique; continuo aguardando.")


def _mesmo_valor(obtido: str, esperado: str) -> bool:
    """Aceita a pontuação que a máscara do site acrescenta (12345678900 -> 123.456.789-00)."""
    a, b = (re.sub(r"[\W_]", "", t).lower() for t in (obtido, esperado))
    return obtido == esperado or (a == b != "")


def _executar(s: Sessao, passo: dict) -> None:
    acao, valor = passo["acao"], passo.get("valor")
    el = _localizar(s, passo)
    if acao in ("clicar", "duplo_clique"):
        _clicar(s, el, duplo=acao == "duplo_clique")
    elif acao == "tecla":
        el.press(valor)
    elif acao == "selecionar":
        el.select_option(label=valor)
    elif acao == "preencher":
        if valor is None:
            raise ErroRotina(f'Falta informar a senha do campo "{passo["alvo"]["nome"]}".')
        el.fill(valor)
        if not valor:
            el.blur()
            return
        if not _mesmo_valor(el.input_value(), valor):         # campos com máscara preferem tecla por tecla
            el.press("Control+a")
            el.press("Delete")
            el.press_sequentially(re.sub(r"\D", "", valor) if re.fullmatch(r"[\d\W_]+", valor) else valor, delay=10)
        obtido = el.input_value()
        el.blur()                             # dispara o AJAX do campo
        if not _mesmo_valor(obtido, valor):
            raise ErroRotina(f'O campo "{passo["alvo"]["nome"]}" não aceitou o valor informado.')


def _diagnostico(s: Sessao, passos, indice, erro) -> Path:
    s.pasta_diagnostico.mkdir(parents=True, exist_ok=True)
    destino = nome_livre(s.pasta_diagnostico, f"diagnostico_{datetime.now():%Y-%m-%d_%H%M%S}.zip")
    mascarados = [{**p, "valor": "***"} if p["acao"] == "preencher" else p for p in passos]
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("erro.txt", f"Passo {indice + 1} de {len(passos)}\nNavegador: {s.canal} {s.navegador.version}\n\n{erro}")
        z.writestr("passos.json", json.dumps(mascarados, ensure_ascii=False, indent=2))
        try:
            z.writestr("tela.png", s.pagina.screenshot(timeout=10000))
        except ErroPlaywright:
            pass
        for n, quadro in enumerate(s.pagina.frames):
            try:
                z.writestr(f"pagina_{n}.html", "\ufeff" + quadro.evaluate(js.HTML_MASCARADO))   # BOM: acentos corretos
            except ErroPlaywright:
                pass
    return destino
