"""Radio de tabela coberto pela célula vizinha. Uso: python testes/teste_cobertura.py msedge|chrome"""
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gravador import automacao  # noqa: E402

CANAL = sys.argv[1] if len(sys.argv) > 1 else "msedge"
cliques = []
PAGINA = """<!DOCTYPE html><style>td{position:relative} input{margin:0;width:14px;height:14px}</style>
<table><tr><td style="width:2px"><input type=radio name=r value=0 onclick="new Image().src='/clique'"></td>
<td><div id=c style="position:absolute;top:0;background:#eee;left:%s">14942</div></td></tr></table>%s"""
VEU = """<div id=v style="position:fixed;inset:0;background:#0003"></div>
<script>setTimeout(()=>v.remove(),5000)</script>"""
CASOS = {"/parcial": PAGINA % ("-15px", ""), "/total": PAGINA % ("-30px;padding:0 30px", ""),
         "/carregando": PAGINA % ("40px", VEU)}


class Site(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/clique":
            cliques.append(time.monotonic())
        corpo = CASOS.get(self.path, "").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)


servidor = ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=servidor.serve_forever, daemon=True).start()
passo = {"acao": "clicar", "frame": None, "alvo": {
    "nome": "0", "tag": "input", "texto": "", "seletores": [{"tipo": "css", "valor": 'input[name="r"][value="0"]'}]}}
for caso in CASOS:
    cliques.clear()
    url = f"http://127.0.0.1:{servidor.server_port}{caso}"
    sessao = automacao.Sessao(url, "", "", CANAL, tempfile.mkdtemp(), lambda *_: None, threading.Event())
    abrir, aberto = sessao.abrir_site, []
    sessao.abrir_site = lambda: (abrir(), aberto.append(time.monotonic()))
    automacao.repetir(sessao, [passo])
    assert len(cliques) == 1, (caso, cliques)
    assert caso != "/carregando" or cliques[0] - aberto[0] > 4, "clicou com a tela bloqueada"
    print(caso, f"OK ({cliques[0] - aberto[0]:.1f}s)")
