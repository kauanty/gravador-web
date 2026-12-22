"""Excel: formatos, sugestões, execução por linha, erros e retomada. Uso: python testes/teste_planilha.py msedge|chrome"""
import csv
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from openpyxl import Workbook, load_workbook

AQUI = Path(__file__).resolve().parent
sys.path[:0] = [str(AQUI.parent), str(AQUI)]
from gravador import automacao, config, erros, fluxo  # noqa: E402
from gravador import planilha as xl  # noqa: E402
import site_falso  # noqa: E402

CANAL = sys.argv[1] if len(sys.argv) > 1 else "msedge"
PASTA = Path(tempfile.mkdtemp())
config.ESPERA_ELEMENTO = 6


def passo(acao, nome, tag, seletor, valor=None, **extra):
    tipo = "xpath" if seletor.startswith("//") else "css"
    return {"acao": acao, "frame": None, "valor": valor, "menu": [], **extra, "alvo": {
        "nome": nome, "tag": tag, "texto": "", "seletores": [{"tipo": tipo, "valor": seletor}]}}


def criar(nome, *linhas):
    livro = Workbook()
    for linha in linhas:
        livro.active.append(linha)
    livro.save(PASTA / nome)
    return xl.ler(PASTA / nome, "Sheet")


# ---- formatos
livro = Workbook().active
def celula(valor, mascara="General"):
    c = livro.cell(1, 1)
    c.value, c.number_format = valor, mascara
    return c


assert xl.texto_da_celula(celula(45, "00000")) == "00045"
assert xl.texto_da_celula(celula("00123")) == "00123"
assert xl.texto_da_celula(celula(1234.5), "1.234,56") == "1.234,50"
assert xl.texto_da_celula(celula(1234.5), "1234.56") == "1234.50"
assert xl.texto_da_celula(celula(1234.5)) == "1234,5"
assert xl.texto_da_celula(celula(12345678901234)) == "12345678901234"
assert xl.texto_da_celula(celula(datetime(2026, 3, 9)), "Só o mês (mm)") == "03"
assert xl.texto_da_celula(celula(None)) == ""
assert [xl.formato_do_exemplo(e) for e in ("30/03/2020", "30032020", "1.234,56", "00123", "", None)] == \
    ["dd/mm/aaaa", "ddmmaaaa", "1.234,56", xl.COMO_ESTA, xl.COMO_ESTA, xl.COMO_ESTA]

# ---- sugestões, incluindo data dividida em três campos e valor repetido em duas colunas
p = criar("s.xlsx", ["Contrato", "Dt_Mov", "Início", "Fim", "Valor"],
          ["0077", datetime(2020, 3, 30), "01/01/2021", "01/01/2021", 1500.5])
campos = [passo("preencher", n, "input", "#x", v) for n, v in (
    ("campo1", "0077"), ("d", "30"), ("m", "03"), ("a", "2020"), ("inicio", "01/01/2021"), ("outro", "01/01/2021"),
    ("vl", "1.500,50"))]
assert xl.sugerir(campos, p) == {
    0: ("Contrato", xl.COMO_ESTA), 1: ("Dt_Mov", "Só o dia (dd)"), 2: ("Dt_Mov", "Só o mês (mm)"),
    3: ("Dt_Mov", "Só o ano (aaaa)"), 4: ("Início", "dd/mm/aaaa"), 6: ("Valor", "1.234,56")}, xl.sugerir(campos, p)

# ---- modelo
campos[6]["baixa_arquivo"] = True
xl.criar_modelo(PASTA / "m.xlsx", [*campos, passo("preencher", "campo1", "input", "#y", "=1+1")])
modelo = load_workbook(PASTA / "m.xlsx").active
assert [c.value for c in modelo[1]] == ["campo1", "d", "m", "a", "inicio", "outro", "vl", "campo1 2", "Arquivo_Final"]
assert modelo["A2"].value == "0077" and modelo["H2"].data_type == "s"
print("Formatos, sugestões e modelo: OK")

# ---- execução no navegador
passos = [
    passo("clicar", "Documentos", "a", '//a[normalize-space(.)="Documentos"]',
          menu=[{"tag": "a", "texto": "", "nome": "Consultas", "seletores": [
              {"tipo": "xpath", "valor": '//a[normalize-space(.)="Consultas"]'}]}]),
    passo("preencher", "Documento", "input", ".doc", "00123"),
    passo("preencher", "Data", "input", ".data", "20/12/2026"),
    passo("clicar", "Pesquisar", "button", '//button[normalize-space(.)="Pesquisar"]'),
    {"acao": "dialogo", "tipo": "confirm", "mensagem": "Confirma pesquisa?", "valor": True, "frame": None},
    passo("clicar", "Baixar", "a", 'a[title="Baixar PDF"]', baixa_arquivo=True),
]
cabecalho = ["Data", "Documento", "arquivo final"]
p = criar("dados.xlsx", cabecalho,
          [datetime(2026, 12, 20), "00123", "Doc A"], [datetime(2026, 1, 5), "FALHA", "Doc B"],
          [None, None, None], ["06/01/2026", "00456", "Doc C.pdf"], [None, "00789", "Doc D"],
          [datetime(2026, 1, 7), None, "Doc E"])
for i, (coluna, formato) in xl.sugerir(passos, p).items():
    passos[i].update(coluna=coluna, formato=formato, obrigatoria=coluna == "Documento")
assert [passos[1]["coluna"], passos[2]["coluna"], passos[2]["formato"]] == ["Documento", "Data", "dd/mm/aaaa"]
fluxo.salvar_fluxo(PASTA / "f.json", "http://x/", passos)
assert "00123" not in (PASTA / "f.json").read_text(encoding="utf-8")
_, passos = fluxo.abrir_fluxo(PASTA / "f.json")

url, execucoes = site_falso.subir(), []


def executar():
    """Cada execução tem a própria pasta; as anteriores contam para a retomada."""
    site_falso.recebidos.clear()
    pasta = PASTA / f"execucao_{len(execucoes) + 1}"
    sessao = automacao.Sessao(url, "maria", "s3nha", CANAL, pasta, lambda *_: None, threading.Event())
    linhas = xl.preparar(passos, xl.ler(PASTA / "dados.xlsx", "Sheet"))
    total = automacao.executar_linhas(sessao, linhas, list(execucoes))
    execucoes.append(pasta)
    pedidos = [parse_qs(urlsplit(r).query, keep_blank_values=True) for r in site_falso.recebidos]
    return total, [(q["doc"][0], q["data"][0]) for q in pedidos]


total, pedidos = executar()
assert total == {"ok": 3, "erro": 2, "pulada": 0}, total
assert pedidos == [("00123", "20/12/2026"), ("00456", "06/01/2026"), ("00789", "")], pedidos
saida = execucoes[0]
assert sorted(f.name for f in saida.glob("*.pdf")) == ["Doc A.pdf", "Doc C.pdf", "Doc D.pdf"]
with open(next(saida.glob("log_*.csv")), encoding="utf-8-sig", newline="") as f:
    log = list(csv.DictReader(f, delimiter=";"))
assert [(r["Linha"], r["Situação"]) for r in log] == \
    [("2", "OK"), ("3", "ERRO"), ("5", "OK"), ("6", "OK"), ("7", "ERRO")], log
assert "obrigatória" in log[4]["Mensagem"]

# Corrige as linhas com erro e roda de novo: só elas são feitas
criar("dados.xlsx", cabecalho, [datetime(2026, 12, 20), "00123", "Doc A"], [datetime(2026, 1, 5), "00222", "Doc B"],
      ["06/01/2026", "00456", "Doc C.pdf"], [None, "00789", "Doc D"], [datetime(2026, 1, 7), "00999", "Doc E"])
total, pedidos = executar()
assert total == {"ok": 2, "erro": 0, "pulada": 3}, total
assert [d for d, _ in pedidos] == ["00222", "00999"], pedidos
assert sorted(f.name for f in execucoes[1].glob("*.pdf")) == ["Doc B.pdf", "Doc E.pdf"]

for nomes, texto in ((["x", "X.pdf"], "repete"), (["a/b"], "não pode ser"), ([None], "vazio")):
    try:
        xl.preparar(passos, criar("ruim.xlsx", cabecalho, *[["01/01/2026", "1", n] for n in nomes]))
    except erros.ErroRotina as e:
        assert texto in str(e), e
    else:
        raise AssertionError(nomes)

# Rotina sem download: a linha concluída também não é refeita
curtos = passos[:3]
linhas = xl.preparar(curtos, p)
novo = lambda n: automacao.Sessao(url, "maria", "s3nha", CANAL, PASTA / f"sem_{n}", lambda *_: None,  # noqa: E731
                                  threading.Event())
assert automacao.executar_linhas(novo(1), linhas[:1])["ok"] == 1
assert automacao.executar_linhas(novo(2), linhas[:1], [PASTA / "sem_1"])["pulada"] == 1
print("Execução, log e retomada: OK")
