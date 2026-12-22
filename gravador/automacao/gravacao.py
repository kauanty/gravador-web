"""Gravação: observa o que a pessoa faz no navegador."""
from urllib.parse import urlsplit

from playwright.sync_api import Error as ErroPlaywright

from ..fluxo import acrescentar_passo
from . import js
from .sessao import Sessao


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
