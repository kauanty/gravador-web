"""Leitura do Excel e ligação entre colunas e campos preenchidos na gravação."""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import date, datetime, time
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .arquivos import chave_arquivo
from .erros import ErroRotina

COLUNA_ARQUIVO = "Arquivo_Final"
COMO_ESTA = "Como está na planilha"
DATAS = {
    "dd/mm/aaaa": "%d/%m/%Y", "dd/mm/aa": "%d/%m/%y", "dd-mm-aaaa": "%d-%m-%Y", "dd.mm.aaaa": "%d.%m.%Y",
    "aaaa-mm-dd": "%Y-%m-%d", "ddmmaaaa": "%d%m%Y", "mm/aaaa": "%m/%Y",
    "Só o dia (dd)": "%d", "Só o mês (mm)": "%m", "Só o ano (aaaa)": "%Y",
}
NUMEROS = {"1.234,56": (".", ","), "1234,56": ("", ","), "1234.56": ("", ".")}
FORMATOS = [COMO_ESTA, *DATAS, *NUMEROS]


class ErroDado(ErroRotina):
    """Problema em uma célula: afeta só aquela linha."""


class Planilha:
    def __init__(self, caminho, titulos, linhas):
        # linhas: [(número da linha no Excel, {título: célula})]
        self.caminho, self.titulos, self.linhas = Path(caminho), titulos, linhas


def normalizar(texto) -> str:
    sem_acento = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", sem_acento.lower())


# ------------------------------------------------------------------- leitura
def _abrir(caminho):
    try:
        return load_workbook(io.BytesIO(Path(caminho).read_bytes()), data_only=True)
    except PermissionError as e:
        raise ErroRotina("Não consegui ler a planilha. Feche-a no Excel e tente de novo.") from e
    except (BadZipFile, InvalidFileException, KeyError, ValueError, OSError) as e:
        raise ErroRotina("Não consegui ler a planilha. Use um arquivo .xlsx ou .xlsm sem senha. Se a empresa "
                         "aplica proteção ou rótulo de confidencialidade, a TI precisa indicar como liberar.") from e


def abas(caminho) -> list[str]:
    return [a.title for a in _abrir(caminho).worksheets if a.sheet_state == "visible"]


def ler(caminho, aba) -> Planilha:
    livro = _abrir(caminho)
    if aba not in livro.sheetnames:
        raise ErroRotina(f'A aba "{aba}" não existe mais na planilha.')
    linhas = list(livro[aba].iter_rows())
    titulos = {i: str(c.value).strip() for i, c in enumerate(linhas[0] if linhas else [])
               if c.value is not None and str(c.value).strip()}
    if not titulos:
        raise ErroRotina("A primeira linha da planilha precisa ter os títulos das colunas.")
    chaves = [normalizar(t) for t in titulos.values()]
    repetidos = {t for t in titulos.values() if chaves.count(normalizar(t)) > 1}
    if repetidos:
        raise ErroRotina("Há títulos de coluna repetidos: " + ", ".join(sorted(repetidos)))
    dados = []
    for n, linha in enumerate(linhas[1:], 2):
        registro = {t: linha[i] for i, t in titulos.items()}
        if any(c.value is not None and str(c.value).strip() for c in registro.values()):
            dados.append((n, registro))
    if not dados:
        raise ErroRotina("A planilha só tem os títulos, sem nenhuma linha de dados.")
    return Planilha(caminho, list(titulos.values()), dados)


# ------------------------------------------------------------------ formatos
def _como_data(valor):
    if isinstance(valor, datetime):
        return valor
    if isinstance(valor, date):
        return datetime(valor.year, valor.month, valor.day)
    for f in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(valor).strip(), f)
        except ValueError:
            pass
    return None


def texto_da_celula(celula, formato=COMO_ESTA) -> str:
    """Texto exato que será digitado no site."""
    v = celula.value
    if v is None or (isinstance(v, str) and not v.strip()):
        return ""
    if celula.data_type == "e":
        raise ErroDado(f"a célula {celula.coordinate} tem um erro do Excel ({v})")
    if formato in DATAS:
        d = _como_data(v)
        if d is None:
            raise ErroDado(f'a célula {celula.coordinate} não tem uma data válida ("{v}")')
        return d.strftime(DATAS[formato])
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, bool):
        return "Sim" if v else "Não"
    if isinstance(v, (date, datetime)):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, time):
        return v.strftime("%H:%M")
    if not isinstance(v, (int, float)):
        return str(v)
    if formato in NUMEROS:
        milhar, decimal = NUMEROS[formato]
        return f"{v:,.2f}".replace(",", "\0").replace(".", decimal).replace("\0", milhar)
    if float(v).is_integer():
        # Formato "00000" do Excel: a célula mostra zeros à esquerda que o número não guarda
        mascara = celula.number_format or ""
        return str(int(v)).zfill(len(mascara) if re.fullmatch(r"0+", mascara) else 0)
    return f"{v:.10f}".rstrip("0").replace(".", ",")


def formato_do_exemplo(exemplo) -> str:
    """Deduz o formato pelo que a pessoa digitou na gravação."""
    exemplo = exemplo or ""
    for nome, f in DATAS.items():
        if nome.startswith("Só") or (nome == "ddmmaaaa" and exemplo[4:6] not in ("19", "20")):
            continue
        try:
            if datetime.strptime(exemplo, f).strftime(f) == exemplo:
                return nome
        except ValueError:
            pass
    if re.fullmatch(r"\d{1,3}(\.\d{3})*,\d{2}", exemplo):
        return "1.234,56"
    if re.fullmatch(r"\d+,\d{2}", exemplo):
        return "1234,56"
    if re.fullmatch(r"\d+\.\d{2}", exemplo):
        return "1234.56"
    return COMO_ESTA


def formato_para(celula, exemplo) -> str:
    """Só aplica formato de data/número quando a célula é mesmo data/número."""
    f = formato_do_exemplo(exemplo)
    if f in DATAS and _como_data(celula.value) is None:
        return COMO_ESTA
    if f in NUMEROS and (isinstance(celula.value, bool) or not isinstance(celula.value, (int, float))):
        return COMO_ESTA
    return f


# ------------------------------------------------------------------- ligação
def ligaveis(passos) -> list[int]:
    return [i for i, p in enumerate(passos) if p["acao"] == "preencher" and not p.get("sensivel")]


def coluna_do_arquivo(planilha):
    return next((t for t in planilha.titulos if normalizar(t) == normalizar(COLUNA_ARQUIVO)), None)


def sugerir(passos, planilha) -> dict:
    """{índice do passo: (coluna, formato)}, só quando não há dúvida."""
    primeira = planilha.linhas[0][1]
    colunas = [t for t in planilha.titulos if t != coluna_do_arquivo(planilha)]
    livres = [i for i in ligaveis(passos) if not passos[i].get("coluna")]
    saida = {}

    # Data dividida em três campos: dia, mês e ano
    for trio in zip(livres, livres[1:], livres[2:]):
        partes = [passos[i]["valor"] or "" for i in trio]
        if trio[0] in saida or not all(map(str.isdigit, partes)) or [len(p) for p in partes] != [2, 2, 4]:
            continue
        iguais = [t for t in colunas
                  if (d := _como_data(primeira[t].value)) and d.strftime("%d%m%Y") == "".join(partes)]
        if len(iguais) == 1:
            for i, f in zip(trio, ("Só o dia (dd)", "Só o mês (mm)", "Só o ano (aaaa)")):
                saida[i] = (iguais[0], f)

    for i in livres:
        if i in saida:
            continue
        exemplo, nome = passos[i]["valor"], normalizar(passos[i]["alvo"]["nome"])
        por_valor = []
        for t in colunas:
            try:
                if exemplo and texto_da_celula(primeira[t], formato_para(primeira[t], exemplo)) == exemplo:
                    por_valor.append(t)
            except ErroDado:
                pass
        por_nome = [t for t in colunas if normalizar(t) == nome]
        if por_nome and (not por_valor or por_nome[0] in por_valor):
            escolha = por_nome[0]
        elif len(por_valor) == 1 and not por_nome:
            escolha = por_valor[0]
        else:
            continue
        saida[i] = (escolha, formato_para(primeira[escolha], exemplo))
    return saida


def preencher_passos(passos, celulas) -> list:
    """Cópia dos passos com os valores daquela linha."""
    saida = []
    for p in passos:
        if p.get("coluna"):
            valor = texto_da_celula(celulas[p["coluna"]], p.get("formato", COMO_ESTA))
            if not valor and p.get("obrigatoria"):
                raise ErroDado(f'a coluna "{p["coluna"]}" é obrigatória e está vazia')
            p = {**p, "valor": valor}
        saida.append(p)
    return saida


def _problema_no_nome(nome):
    if not nome:
        return f"{COLUNA_ARQUIVO} vazio"
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', nome) or nome.endswith(".") \
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", nome):
        return f'"{nome}" não pode ser nome de arquivo (evite / \\ : * ? " < > |)'
    if len(nome) > 150:
        return f"{COLUNA_ARQUIVO} tem mais de 150 caracteres"
    return None


def preparar(passos, planilha) -> list[dict]:
    """Confere a planilha inteira antes de abrir o site e devolve as linhas prontas."""
    faltam = sorted({p["coluna"] for p in passos if p.get("coluna")} - set(planilha.titulos))
    if faltam:
        raise ErroRotina("A planilha não tem estas colunas usadas no fluxo: " + ", ".join(faltam))
    baixa = any(p.get("baixa_arquivo") for p in passos)
    coluna = coluna_do_arquivo(planilha)
    if baixa and not coluna:
        raise ErroRotina(f'A rotina baixa arquivo, então a planilha precisa da coluna "{COLUNA_ARQUIVO}".')

    linhas, problemas, nomes = [], [], {}
    for numero, celulas in planilha.linhas:
        item = {"linha": numero, "arquivo": "", "passos": None, "erro": None}
        linhas.append(item)
        if baixa:
            try:
                item["arquivo"] = nome = texto_da_celula(celulas[coluna])
                problema = _problema_no_nome(nome)
            except ErroDado as e:
                nome, problema = "", str(e)
            chave = chave_arquivo(nome)
            if not problema and chave in nomes:
                problema = f'"{nome}" repete o nome da linha {nomes[chave]}'
            if problema:
                problemas.append(f"Linha {numero}: {problema}")
            nomes.setdefault(chave, numero)
        try:
            item["passos"] = preencher_passos(passos, celulas)
        except ErroDado as e:
            item["erro"] = str(e)
    if problemas:
        resto = f"\n... e mais {len(problemas) - 10}" if len(problemas) > 10 else ""
        raise ErroRotina("Corrija a planilha antes de executar:\n\n" + "\n".join(problemas[:10]) + resto)
    return linhas


def criar_modelo(caminho, passos) -> dict:
    """Cria um Excel com uma coluna por campo. Devolve {índice do passo: título}."""
    livro = Workbook()
    aba = livro.active
    aba.title = "Dados"
    colunas, ligacao = {}, {}                               # colunas: {título: exemplo}
    reservados = {normalizar(COLUNA_ARQUIVO)} | {normalizar(p["coluna"]) for p in passos if p.get("coluna")}
    for i in ligaveis(passos):
        p = passos[i]
        if p.get("coluna"):
            titulo = p["coluna"]
            colunas.setdefault(titulo, "")
        else:
            base = titulo = p["alvo"]["nome"].strip(" :*") or "Campo"
            n = 2
            while normalizar(titulo) in reservados:
                titulo, n = f"{base} {n}", n + 1
            reservados.add(normalizar(titulo))
            colunas[titulo] = p["valor"] or ""
        ligacao[i] = titulo
    if any(p.get("baixa_arquivo") for p in passos):
        colunas[COLUNA_ARQUIVO] = ""
    for c, (titulo, exemplo) in enumerate(colunas.items(), 1):
        aba.cell(1, c, titulo)
        aba.column_dimensions[aba.cell(1, c).column_letter].width = max(16, len(titulo) + 4)
        for linha in range(2, 1002):
            aba.cell(linha, c).number_format = "@"          # texto: preserva zeros à esquerda
        if exemplo:
            aba.cell(2, c).value = exemplo
            aba.cell(2, c).data_type = "s"                  # nunca vira fórmula
    aba.freeze_panes = "A2"
    try:
        livro.save(caminho)
    except PermissionError as e:
        raise ErroRotina("Não consegui salvar. Se esse arquivo estiver aberto no Excel, feche-o.") from e
    return ligacao
