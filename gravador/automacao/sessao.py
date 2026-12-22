"""Uma janela do Edge ou do Chrome já instalado, aberta pelo Playwright."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as ErroPlaywright
from playwright.sync_api import sync_playwright

from .. import config
from ..arquivos import nome_livre
from ..erros import Cancelado, ErroFatal, ErroRotina, ErroSite
from ..fluxo import normalizar_url
from . import js


class Sessao:
    """Uma janela do navegador. Deve ser usada inteira dentro de uma única thread."""

    def __init__(self, url, usuario, senha, canal, pasta, avisar, cancelar: threading.Event, headless=False,
                 espera=None, pasta_diagnostico=None):
        self.url = normalizar_url(url)
        self.usuario, self.senha, self.canal = usuario, senha, canal
        self.pasta = Path(pasta)
        self.pasta_diagnostico = Path(pasta_diagnostico or pasta)
        self.espera = espera or config.ESPERA_ELEMENTO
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
        limite = time.monotonic() - config.ESPERA_AJAX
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
