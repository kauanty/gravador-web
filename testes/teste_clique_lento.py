"""Botão cuja resposta demora: deve ser clicado uma única vez. Uso: python testes/teste_clique_lento.py msedge|chrome"""
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gravador import automacao  # noqa: E402

CANAL = sys.argv[1] if len(sys.argv) > 1 else "msedge"
pedidos = []
PAGINAS = {
    "/": """<form action="/resultado" method="post"><input type="submit" id="f:consultar" value="Consultar"></form>""",
    "/resultado": """<input type="radio" name="r" value="0" onclick="setTimeout(() => d.disabled = false, 4000)">
<button id="d" disabled onclick="fetch('/detalhe')">Detalhar</button>""",
}


class Site(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def responder(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path in ("/resultado", "/detalhe"):
            pedidos.append(self.path)
        if self.path == "/resultado":
            time.sleep(8)
        corpo = PAGINAS.get(self.path, "").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    do_GET = do_POST = responder


def clicar(nome, tag, css):
    return {"acao": "clicar", "frame": None,
            "alvo": {"nome": nome, "tag": tag, "texto": "", "seletores": [{"tipo": "css", "valor": css}]}}


servidor = ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=servidor.serve_forever, daemon=True).start()
passos = [clicar("Consultar", "input", '[id="f:consultar"]'), clicar("0", "input", 'input[name="r"][value="0"]'),
          clicar("Detalhar", "button", "#d")]
url = f"http://127.0.0.1:{servidor.server_port}/"
sessao = automacao.Sessao(url, "", "", CANAL, tempfile.mkdtemp(), lambda *_: None, threading.Event())
try:
    automacao.repetir(sessao, passos)
finally:
    print("Pedidos recebidos:", pedidos)
assert pedidos == ["/resultado", "/detalhe"], pedidos
print("OK")
