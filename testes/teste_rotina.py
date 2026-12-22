"""Grava e repete uma rotina no site de teste. Uso: python testes/teste_rotina.py msedge|chrome"""
import sys
import tempfile
import threading
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path[:0] = [str(AQUI.parent), str(AQUI)]
from gravador import automacao, erros, fluxo  # noqa: E402
import site_falso  # noqa: E402

CANAL = sys.argv[1] if len(sys.argv) > 1 else "msedge"
PASTA = Path(tempfile.mkdtemp())


def sessao(url, usuario="", senha="", parar=None):
    return automacao.Sessao(url, usuario, senha, CANAL, PASTA, lambda *_: None, parar or threading.Event())


def fazer_rotina(p):
    """Faz o papel da pessoa durante a gravação."""
    p.get_by_text("Consultas", exact=True).hover()
    p.get_by_text("Documentos", exact=True).click()
    p.locator(".doc").click()
    p.keyboard.type("00123")
    p.locator(".data").click()
    p.keyboard.type("20122026")
    p.locator("select").focus()
    p.keyboard.press("R")
    p.locator(".ui-radiobutton-box").nth(1).click()
    p.get_by_text("Urgente").click()
    p.locator(".ui-selectonemenu-trigger").click()
    p.locator("li[data-label=Recibo]").click()
    p.get_by_role("button", name="Pesquisar").click()
    p.get_by_title("Baixar PDF").click()
    p.wait_for_timeout(1000)


def testar(exige_login):
    site_falso.recebidos.clear()
    url = site_falso.subir(exige_login)
    login = ("maria", "s3nha") if exige_login else ("", "")
    parar = threading.Event()
    s = sessao(url, *login, parar)
    abrir = s.abrir_site

    def abrir_e_agir():
        abrir()
        s.pagina.on("dialog", lambda d: d.accept())
        fazer_rotina(s.pagina)
        parar.set()

    s.abrir_site = abrir_e_agir
    arquivo = PASTA / "t.fluxo.json"
    fluxo.salvar_fluxo(arquivo, url, automacao.gravar(s))
    _, passos = fluxo.abrir_fluxo(arquivo)
    for p in passos:
        print("  ", fluxo.descrever_passo(p))
    baixados = automacao.repetir(sessao(url, *login), passos)
    assert len(baixados) == 1 and baixados[0].read_bytes().startswith(b"%PDF")
    pedidos = site_falso.recebidos
    assert len(pedidos) == 2 and pedidos[0] == pedidos[1], pedidos
    esperado = "/pdf?doc=00123&data=20%2F12%2F2026&uf=2&pessoa=J&tipo=Recibo&urg=true"
    assert pedidos[0] == esperado, pedidos[0]
    if exige_login:
        for ruim, texto in ((("", ""), "pede login"), (("maria", "errada"), "recusados")):
            try:
                automacao.repetir(sessao(url, *ruim), passos)
            except erros.ErroRotina as e:
                assert texto in str(e), e
            else:
                raise AssertionError("deveria ter recusado o login")


for exige in (False, True):
    print("Com login:" if exige else "Sem login:")
    testar(exige)
    print("   OK")
