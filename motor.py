"""Motor do gravador: grava e repete rotinas usando o Edge ou o Chrome já instalado."""
from __future__ import annotations

import json
import re
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import Error as ErroPlaywright
from playwright.sync_api import TimeoutError as TempoEsgotado
from playwright.sync_api import sync_playwright

import scripts_js as js

VERSAO_FLUXO = 1
ESPERA_ELEMENTO = 30       # segundos procurando um elemento
ESPERA_AJAX = 60           # segundos esperando a tela terminar de atualizar
ESPERA_RESPOSTA = 120      # segundos esperando o site responder a um clique
ESPERA_DOWNLOAD = 180      # segundos esperando um arquivo
ACOES = {"clicar", "duplo_clique", "preencher", "selecionar", "tecla", "dialogo"}


class ErroRotina(Exception):
    """Erro com mensagem pronta para mostrar ao usuário."""


class Cancelado(Exception):
    pass


# --------------------------------------------------------------------- fluxo
def normalizar_url(url: str) -> str:
    """Completa o https:// e remove usuário/senha que estejam embutidos na URL."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    p = urlsplit(url)
    if not p.hostname:
        raise ErroRotina("Endereço do site inválido.")
    return urlunsplit((p.scheme.lower(), p.netloc.rpartition("@")[2], p.path or "/", p.query, p.fragment))


def salvar_fluxo(caminho, url: str, passos: list) -> None:
    """Salva a rotina. Valores de campos de senha nunca vão para o arquivo."""
    limpos = [{**p, "valor": None} if p.get("sensivel") else p for p in passos]
    dados = {"versao": VERSAO_FLUXO, "url": url, "passos": limpos}
    Path(caminho).write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")


def abrir_fluxo(caminho) -> tuple[str, list]:
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        versao, url, passos = dados["versao"], normalizar_url(dados["url"]), dados["passos"]
        validos = all(p["acao"] in ACOES and (p["acao"] == "dialogo" or p["alvo"]["seletores"]) for p in passos)
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ErroRotina("Este arquivo não é um fluxo válido.") from e
    if versao != VERSAO_FLUXO or not validos:
        raise ErroRotina("Este fluxo não é compatível com esta versão do programa.")
    return url, passos


def descrever_passo(p: dict) -> str:
    nome = (p.get("alvo") or {}).get("nome", "")
    acao = p["acao"]
    if acao == "preencher":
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


# ----------------------------------------------------------------- navegador
def nome_livre(pasta: Path, nome: str) -> Path:
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", nome).strip(" .") or "arquivo"
    destino, n = pasta / nome, 2
    while destino.exists():
        destino = pasta / f"{Path(nome).stem} ({n}){Path(nome).suffix}"
        n += 1
    return destino


class Sessao:
    """Uma janela do navegador. Deve ser usada inteira dentro de uma única thread."""

    def __init__(self, url, usuario, senha, canal, pasta, avisar, cancelar: threading.Event, headless=False):
        self.url = normalizar_url(url)
        self.usuario, self.senha, self.canal = usuario, senha, canal
        self.pasta = Path(pasta)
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
                raise ErroRotina(self._motivo_recusa(recusas)) from e
            raise ErroRotina(f"Não consegui abrir o site.\n\nDetalhe: {str(e).splitlines()[0]}") from e
        finally:
            self.pagina.remove_listener("response", ouvinte)
        if r and r.status == 401:
            raise ErroRotina(self._motivo_recusa([r.url]))
        if r and r.status >= 400:
            raise ErroRotina(f"O site respondeu com erro {r.status}.")

    def _motivo_recusa(self, enderecos) -> str:
        if not self.usuario:
            return "O site pede login. Preencha Usuário e Senha e tente de novo."
        pedido, atual = urlsplit(enderecos[-1] if enderecos else self.url), urlsplit(self.url)
        if (pedido.scheme, pedido.netloc) != (atual.scheme, atual.netloc):
            return (f"O login foi pedido por outro endereço: {pedido.scheme}://{pedido.netloc}\n\n"
                    "Se for mesmo o seu sistema, use esse endereço no campo Site.")
        return "Usuário ou senha recusados pelo site."

    def verificar_cancelamento(self):
        if self.cancelar.is_set():
            raise Cancelado

    def salvar_download(self, download) -> Path:
        destino = nome_livre(self.pasta, download.suggested_filename)
        download.save_as(destino)
        self.avisar("log", f"Arquivo salvo: {destino.name}")
        return destino


# ------------------------------------------------------------------ gravação
def gravar(sessao: Sessao) -> list:
    """Grava até o usuário pedir para parar (ou fechar o navegador)."""
    passos: list = []
    with sessao as s:
        def ao_receber(origem, passo):
            if passo["acao"] == "aviso":
                return s.avisar("log", passo["mensagem"])
            quadro = origem["frame"]
            passo["frame"] = _identificar_frame(quadro)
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


def _identificar_frame(quadro):
    """None para a página principal; nome/caminho/posição para iframes."""
    if quadro.parent_frame is None:
        return None
    return {"nome": quadro.name, "caminho": urlsplit(quadro.url).path,
            "indice": quadro.page.frames.index(quadro)}


# ---------------------------------------------------------------- repetição
def repetir(sessao: Sessao, passos: list) -> list[Path]:
    """Refaz todos os passos. Em caso de falha, gera o pacote de diagnóstico."""
    arquivos: list[Path] = []
    with sessao as s:
        s.pagina = s.contexto.new_page()
        respostas: list = []

        def ao_abrir_dialogo(d):
            esperado = respostas.pop(0) if respostas else None
            if esperado is None:
                s.avisar("log", f'Aviso inesperado do site: "{d.message}"')
                aceitar, texto = d.type in ("alert", "beforeunload"), None
            else:
                aceitar = esperado["valor"] not in (False, None)
                texto = esperado["valor"] if isinstance(esperado["valor"], str) else None
            if aceitar:
                d.accept(texto) if texto is not None else d.accept()
            else:
                d.dismiss()

        s.pagina.on("dialog", ao_abrir_dialogo)
        s.abrir_site()
        for i, passo in enumerate(passos):
            s.verificar_cancelamento()
            s.avisar("andamento", i)
            if passo["acao"] == "dialogo":
                continue                      # já respondido durante o passo que o abriu
            respostas[:] = _dialogos_seguintes(passos, i)
            try:
                _esperar_pronto(s)
                if passo.get("baixa_arquivo"):
                    with s.pagina.expect_download(timeout=ESPERA_DOWNLOAD * 1000) as d:
                        _executar(s, passo)
                    arquivos.append(s.salvar_download(d.value))
                else:
                    _executar(s, passo)
            except (ErroPlaywright, ErroRotina) as e:
                s.verificar_cancelamento()
                if s.pagina.is_closed():
                    raise ErroRotina("O navegador foi fechado antes do fim da rotina.") from e
                motivo = "O arquivo esperado não foi baixado." \
                    if isinstance(e, TempoEsgotado) and passo.get("baixa_arquivo") else str(e).splitlines()[0]
                pacote = _diagnostico(s, passos, i, str(e))
                raise ErroRotina(f"Falhou no passo {i + 1}: {descrever_passo(passo)}\n\n{motivo}\n\n"
                                 f"Diagnóstico salvo em:\n{pacote}") from e
        _esperar_pronto(s)
        s.pagina.wait_for_timeout(1500)       # deixa a pessoa ver o resultado
    return arquivos


def _dialogos_seguintes(passos, i) -> list:
    saida = []
    for p in passos[i + 1:]:
        if p["acao"] != "dialogo":
            break
        saida.append(p)
    return saida


def _esperar_pronto(s: Sessao) -> None:
    """Espera carregamento e AJAX terminarem e a tela ficar parada por um instante."""
    limite, estaveis = time.monotonic() + ESPERA_AJAX, 0
    while estaveis < 3:
        s.verificar_cancelamento()
        if time.monotonic() > limite:
            s.avisar("log", "A tela continua carregando; seguindo mesmo assim.")
            return
        try:
            pronto = all(q.evaluate(js.PRONTO) for q in s.pagina.frames if q.url != "about:blank")
        except ErroPlaywright:
            if s.pagina.is_closed():
                raise
            pronto = False                    # a página trocou no meio da consulta
        estaveis = estaveis + 1 if pronto else 0
        s.pagina.wait_for_timeout(100)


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
    """Primeiro seletor que aponta para exatamente um elemento visível e do tipo certo."""
    for sel in alvo["seletores"]:
        base = quadro.locator(f'{sel["tipo"]}={sel["valor"]}')
        visiveis = base.locator("visible=true")
        if visiveis.count() != 1:
            continue
        tag, texto = visiveis.evaluate(
            "e => [e.tagName.toLowerCase(), (e.innerText || e.value || '').replace(/\\s+/g, ' ').trim()]")
        if tag != alvo["tag"]:
            continue
        # O caminho estrutural é frágil: só vale se o texto também bater.
        if sel.get("estrutural") and alvo["texto"] and texto != alvo["texto"]:
            continue
        return visiveis
    return None


def _localizar(s: Sessao, passo: dict):
    limite = time.monotonic() + ESPERA_ELEMENTO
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
                        s.pagina.wait_for_timeout(250)
                if passo.get("menu"):
                    achado = _tentar_achar(quadro, passo["alvo"])
                    if achado:
                        return achado
        except ErroPlaywright:
            if s.pagina.is_closed():
                raise
        s.pagina.wait_for_timeout(250)
    raise ErroRotina(f'Não encontrei "{passo["alvo"]["nome"]}" na tela em {ESPERA_ELEMENTO} segundos.')


def _clicar(s: Sessao, el, duplo=False) -> None:
    """Clica uma única vez, contornando elementos cobertos pela célula ao lado.

    As tentativas usam trial=True, que só verifica se dá para clicar. O clique de verdade acontece
    uma vez e nunca é repetido: a resposta pode demorar, e repetir enviaria a ação em dobro.
    Uma cobertura vinda de outra parte da tela (ex.: "Carregando...") é aguardada, não contornada.
    """
    limite = time.monotonic() + ESPERA_ELEMENTO
    clicar = el.dblclick if duplo else el.click
    opcoes = {}
    while True:
        s.verificar_cancelamento()
        try:
            clicar(trial=True, timeout=3000, **opcoes)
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
        if el.input_value() != valor:         # campos com máscara preferem tecla por tecla
            el.press("Control+a")
            el.press("Delete")
            el.press_sequentially(re.sub(r"\D", "", valor) if re.fullmatch(r"[\d\W_]+", valor) else valor, delay=30)
        obtido = el.input_value()
        el.blur()                             # dispara o AJAX do campo
        if obtido != valor:
            raise ErroRotina(f'O campo "{passo["alvo"]["nome"]}" não aceitou o valor gravado.')


def _diagnostico(s: Sessao, passos, indice, erro) -> Path:
    destino = nome_livre(s.pasta, f"diagnostico_{datetime.now():%Y-%m-%d_%H%M%S}.zip")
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
