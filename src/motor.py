"""Motor do gravador: grava e repete rotinas usando o Edge ou o Chrome já instalado."""
from __future__ import annotations

import csv
import ctypes
import hashlib
import json
import os
import re
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import Error as ErroPlaywright
from playwright.sync_api import TimeoutError as TempoEsgotado
from playwright.sync_api import sync_playwright

from . import scripts_js as js


# ======================================================================
# Tempos de espera, em segundos
# ======================================================================
ESPERA_ELEMENTO = 5        # procurando um botão ou campo (padrão; cada fluxo pode mudar)
ESPERA_AJAX = 60           # esperando a tela terminar de atualizar
ESPERA_RESPOSTA = 120      # esperando o site responder a um clique
ESPERA_DOWNLOAD = 180      # esperando um arquivo


# ======================================================================
# Erros com mensagem pronta para o usuário
# ======================================================================
class ErroRotina(Exception):
    """Erro com mensagem pronta para mostrar ao usuário."""


class ErroSite(ErroRotina):
    """O site não abriu."""


class ErroFatal(ErroRotina):
    """Não adianta continuar com as próximas linhas (login recusado, navegador fechado)."""


class ErroPasso(ErroRotina):
    def __init__(self, resumo, pacote):
        super().__init__(resumo + (f"\n\nDiagnóstico salvo em:\n{pacote}" if pacote else ""))
        self.resumo = " ".join(resumo.split())


class Cancelado(Exception):
    pass


# ======================================================================
# Arquivo do fluxo e descrição dos passos
# ======================================================================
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
        espera = int(dados.get("espera") or ESPERA_ELEMENTO)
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


# ======================================================================
# Nomes dos arquivos baixados
# ======================================================================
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


# ======================================================================
# Janela do navegador
# ======================================================================
class Sessao:
    """Uma janela do navegador. Deve ser usada inteira dentro de uma única thread."""

    def __init__(self, url, usuario, senha, canal, pasta, avisar, cancelar: threading.Event, headless=False,
                 espera=None, pasta_diagnostico=None):
        self.url = normalizar_url(url)
        self.usuario, self.senha, self.canal = usuario, senha, canal
        self.pasta = Path(pasta)
        self.pasta_diagnostico = Path(pasta_diagnostico or pasta)
        self.espera = espera or ESPERA_ELEMENTO
        self._carregando: dict = {}           # navegações em andamento -> início
        self.avisar, self.cancelar, self.headless = avisar, cancelar, headless

    def __enter__(self):
        self.pasta.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        try:
            try:
                self.navegador = self._pw.chromium.launch(
                    channel=self.canal, headless=self.headless, args=["--start-maximized"])
            except ErroPlaywright as e:
                nome = "Edge" if self.canal == "msedge" else "Chrome"
                raise ErroRotina(
                    f"Não consegui abrir o {nome}. Ele pode não estar instalado, ou uma política da empresa "
                    f"pode bloquear a automação.\n\nDetalhe: {str(e).splitlines()[0]}") from e
            opcoes = {"no_viewport": True, "accept_downloads": True}
            if self.usuario:
                p = urlsplit(self.url)
                # "origin" impede que a senha seja entregue a qualquer outro site
                opcoes["http_credentials"] = {"username": self.usuario, "password": self.senha,
                                              "origin": f"{p.scheme}://{p.netloc}"}
            self.contexto = self.navegador.new_context(**opcoes)
            self.contexto.add_init_script(js.MONITOR)
            self.contexto.on("request", self._ao_pedir)
            self.contexto.on("requestfinished", lambda r: self._carregando.pop(r, None))
            self.contexto.on("requestfailed", lambda r: self._carregando.pop(r, None))
            return self
        except BaseException:
            self._pw.stop()
            raise

    def __exit__(self, *_):
        try:
            self.navegador.close()
        except ErroPlaywright:
            pass
        self._pw.stop()

    def abrir_site(self):
        recusas = []
        ouvinte = lambda r: recusas.append(r.url) if r.status == 401 else None  # noqa: E731
        self.pagina.on("response", ouvinte)
        try:
            r = self.pagina.goto(self.url, wait_until="domcontentloaded", timeout=90000)
        except ErroPlaywright as e:
            self.verificar_cancelamento()
            if recusas or "ERR_INVALID_AUTH_CREDENTIALS" in str(e):
                raise ErroFatal(self._motivo_recusa(recusas)) from e
            raise ErroSite(f"Não consegui abrir o site.\n\nDetalhe: {str(e).splitlines()[0]}") from e
        finally:
            self.pagina.remove_listener("response", ouvinte)
        if r and r.status == 401:
            raise ErroFatal(self._motivo_recusa([r.url]))
        if r and r.status >= 400:
            raise ErroSite(f"O site respondeu com erro {r.status}.")

    def _motivo_recusa(self, enderecos) -> str:
        if not self.usuario:
            return "O site pede login. Preencha Usuário e Senha e tente de novo."
        pedido, atual = urlsplit(enderecos[-1] if enderecos else self.url), urlsplit(self.url)
        if (pedido.scheme, pedido.netloc) != (atual.scheme, atual.netloc):
            return (f"O login foi pedido por outro endereço: {pedido.scheme}://{pedido.netloc}\n\n"
                    "Se for mesmo o seu sistema, use esse endereço no campo Site.")
        return "Usuário ou senha recusados pelo site."

    def _ao_pedir(self, pedido):
        try:
            if pedido.is_navigation_request():
                self._carregando[pedido] = time.monotonic()
        except ErroPlaywright:
            pass

    def navegando(self) -> bool:
        """Há uma página nova sendo carregada (ex.: depois de clicar em Consultar)."""
        limite = time.monotonic() - ESPERA_AJAX
        for pedido, inicio in list(self._carregando.items()):
            if inicio < limite:
                self._carregando.pop(pedido, None)
        return bool(self._carregando)

    def verificar_cancelamento(self):
        if self.cancelar.is_set():
            raise Cancelado

    def salvar_download(self, download, nome=None) -> Path:
        sugerido = download.suggested_filename
        if nome:
            extensao = Path(sugerido).suffix
            sugerido = nome if nome.lower().endswith(extensao.lower()) else nome + extensao
        destino = nome_livre(self.pasta, sugerido)
        # Só recebe o nome final depois de completo; a retomada depende disso.
        parcial = destino.with_name(destino.name + ".parcial")
        download.save_as(parcial)
        os.replace(parcial, destino)
        self.avisar("log", f"Arquivo salvo: {destino.name}")
        return destino


# ======================================================================
# Gravação
# ======================================================================
def gravar(sessao: Sessao) -> list:
    """Grava até o usuário pedir para parar (ou fechar o navegador)."""
    passos: list = []
    with sessao as s:
        def ao_receber(origem, passo):
            if passo["acao"] == "aviso":
                return s.avisar("log", passo["mensagem"])
            quadro = origem["frame"]
            passo["frame"] = identificar_frame(quadro)
            acrescentar_passo(passos, passo)
            s.avisar("passos", [dict(p) for p in passos])

        def ao_baixar(download):
            for p in reversed(passos):
                if p["acao"] in ("clicar", "duplo_clique", "tecla", "selecionar"):
                    p["baixa_arquivo"] = True
                    break
            s.avisar("passos", [dict(p) for p in passos])
            baixados.append(download)

        baixados: list = []
        s.contexto.expose_binding("__gwPasso", ao_receber)
        s.contexto.add_init_script(js.GRAVADOR)
        s.pagina = s.contexto.new_page()
        fechou = []
        s.pagina.on("close", lambda *_: fechou.append(1))
        s.pagina.on("download", ao_baixar)
        # Com um ouvinte registrado, a caixa fica na tela para a pessoa responder.
        s.pagina.on("dialog", lambda d: s.avisar("log", "O site mostrou um aviso: responda na janela dele."))
        s.contexto.on("page", lambda p: s.avisar(
            "log", "Atenção: o site abriu outra janela. O protótipo só repete ações da janela principal."))
        s.abrir_site()
        s.avisar("log", "Gravando. Faça a rotina no navegador e, ao terminar, clique em Parar gravação.")

        while not s.cancelar.is_set() and not fechou and s.navegador.is_connected():
            try:
                s.pagina.wait_for_timeout(100)
                while baixados:
                    s.salvar_download(baixados.pop(0))
            except ErroPlaywright:
                break
        if not fechou:
            # Campo em que a pessoa digitou e não saiu antes de parar
            for quadro in s.pagina.frames:
                try:
                    quadro.evaluate("() => window.__gwDescarregar && window.__gwDescarregar()")
                except ErroPlaywright:
                    pass
            try:
                s.pagina.wait_for_timeout(300)
                while baixados:
                    s.salvar_download(baixados.pop(0))
            except ErroPlaywright:
                pass
    return passos


def identificar_frame(quadro):
    """None para a página principal; nome/caminho/posição para iframes."""
    if quadro.parent_frame is None:
        return None
    return {"nome": quadro.name, "caminho": urlsplit(quadro.url).path,
            "indice": quadro.page.frames.index(quadro)}


# ======================================================================
# Repetição de cada passo
# ======================================================================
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
                with s.pagina.expect_download(timeout=ESPERA_DOWNLOAD * 1000) as d:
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
    limite, estaveis = time.monotonic() + ESPERA_AJAX, 0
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
        clicar(timeout=ESPERA_RESPOSTA * 1000, **opcoes)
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


# ======================================================================
# Execução: uma vez ou uma vez por linha do Excel
# ======================================================================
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
