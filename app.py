"""Gravador Web: grava uma rotina num site e a repete com dados do Excel."""
import re
import shutil
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QFile, QFileSystemWatcher, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout, QWidget,
)

from src import caminhos, motor
from src import planilha as xl
from src.motor import Cancelado, ErroRotina, descrever_passo, ler_fluxo, normalizar_url, salvar_fluxo


# Cores que funcionam no tema claro e no escuro do sistema
_CORES = {"erro": ("#b42318", "#ff8a80"), "ok": ("#166534", "#81c995")}


def escuro(widget) -> bool:
    return widget.palette().color(QPalette.ColorRole.Window).lightness() < 128


def colorir(rotulo, tipo=None) -> None:
    """Pinta um texto de aviso; sem tipo, volta à cor padrão do sistema."""
    rotulo.setStyleSheet(f"color: {_CORES[tipo][escuro(rotulo)]}" if tipo else "")


FIXO = "Valor fixo"


class DialogoColunas(QDialog):
    """Escolhe, para cada campo preenchido na gravação, de onde vem o dado."""

    def __init__(self, pai, passos, planilha):
        super().__init__(pai)
        self.setWindowTitle("Ligar colunas do Excel")
        self.resize(1040, 420)
        self.passos, self.planilha = passos, planilha
        self.indices = xl.ligaveis(passos)
        sugestoes = xl.sugerir(passos, planilha)
        self.tabela = QTableWidget(len(self.indices), 6)
        self.tabela.setHorizontalHeaderLabels([
            "Campo no site", "Digitado na gravação", "De onde vem", "Formato", "Obrigatória",
            f"Vai preencher (linha {planilha.linhas[0][0]})"])
        self.tabela.verticalHeader().hide()
        cabecalho = self.tabela.horizontalHeader()
        cabecalho.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        cabecalho.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.controles = []
        faltando = set()
        for n, i in enumerate(self.indices):
            p = passos[i]
            coluna, formato = p.get("coluna"), p.get("formato", xl.COMO_ESTA)
            if coluna and coluna not in planilha.titulos:
                faltando.add(coluna)
                coluna = None
            if not coluna and i in sugestoes:
                coluna, formato = sugestoes[i]
            colunas = QComboBox()
            colunas.addItem(FIXO, None)
            for t in planilha.titulos:
                colunas.addItem(t, t)
            colunas.setCurrentIndex(max(0, colunas.findData(coluna)))
            formatos = QComboBox()
            formatos.addItems(xl.FORMATOS)
            formatos.setCurrentText(formato)
            obrigatoria = QCheckBox()
            obrigatoria.setChecked(bool(p.get("obrigatoria")))
            self._texto(n, 0, f'{i + 1}. {p["alvo"]["nome"]}')
            self._texto(n, 1, p["valor"] if p["valor"] is not None else "(não salvo)")
            for c, w in ((2, colunas), (3, formatos), (4, obrigatoria)):
                self.tabela.setCellWidget(n, c, w)
            self.controles.append((colunas, formatos, obrigatoria))
            colunas.currentIndexChanged.connect(lambda _, n=n: self.trocar_coluna(n))
            formatos.currentIndexChanged.connect(lambda _, n=n: self.mostrar_previa(n))
            self.mostrar_previa(n)
        ajuda = QLabel("Confira a última coluna: é o que será digitado no site. Cliques e seleções se repetem "
                       "como foram gravados. A coluna Arquivo_Final dá nome aos downloads e não precisa ser ligada.")
        ajuda.setWordWrap(True)
        botoes = QDialogButtonBox()
        botoes.addButton("Confirmar", QDialogButtonBox.ButtonRole.AcceptRole)
        botoes.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        botoes.accepted.connect(self.accept)
        botoes.rejected.connect(self.reject)
        caixa = QVBoxLayout(self)
        caixa.addWidget(ajuda)
        if faltando:
            aviso = QLabel("Esta planilha não tem: " + ", ".join(sorted(faltando)) + ". Escolha outra coluna.")
            colorir(aviso, "erro")
            caixa.addWidget(aviso)
        caixa.addWidget(self.tabela)
        caixa.addWidget(botoes)

    def _texto(self, linha, coluna, texto):
        item = QTableWidgetItem(texto)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setToolTip(texto)
        self.tabela.setItem(linha, coluna, item)

    def trocar_coluna(self, n):
        colunas, formatos, _ = self.controles[n]
        if colunas.currentData():
            celula = self.planilha.linhas[0][1][colunas.currentData()]
            formatos.setCurrentText(xl.formato_para(celula, self.passos[self.indices[n]]["valor"]))
        self.mostrar_previa(n)

    def mostrar_previa(self, n):
        colunas, formatos, obrigatoria = self.controles[n]
        titulo = colunas.currentData()
        formatos.setEnabled(titulo is not None)
        obrigatoria.setEnabled(titulo is not None)
        if titulo is None:
            valor = self.passos[self.indices[n]]["valor"]
            texto = "(escolha uma coluna)" if valor is None else valor
        else:
            celula = self.planilha.linhas[0][1][titulo]
            try:
                texto = xl.texto_da_celula(celula, formatos.currentText()) or "(em branco)"
            except ErroRotina as e:
                texto = f"Atenção: {e}"
        self._texto(n, 5, texto)

    def accept(self):
        for n, i in enumerate(self.indices):
            if self.controles[n][0].currentData() is None and self.passos[i]["valor"] is None:
                nome = self.passos[i]["alvo"]["nome"]
                QMessageBox.warning(self, "Falta escolher", f'Escolha a coluna do campo "{nome}".')
                return
        super().accept()

    def aplicar(self):
        for n, i in enumerate(self.indices):
            colunas, formatos, obrigatoria = self.controles[n]
            p = self.passos[i]
            for k in ("coluna", "formato", "obrigatoria"):
                p.pop(k, None)
            if colunas.currentData():
                p.update(coluna=colunas.currentData(), formato=formatos.currentText(),
                         obrigatoria=obrigatoria.isChecked())


EXT = ".fluxo.json"


class Item(QTableWidgetItem):
    """Item da lista de fluxos que ordena pela chave guardada, não pelo texto."""

    def __lt__(self, outro):
        return self.data(Qt.ItemDataRole.UserRole + 1) < outro.data(Qt.ItemDataRole.UserRole + 1)


def _item(texto, chave, caminho=None):
    item = Item(str(texto))
    item.setData(Qt.ItemDataRole.UserRole + 1, chave)
    if caminho:
        item.setData(Qt.ItemDataRole.UserRole, str(caminho))
    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
    return item


def _nome_do_fluxo(caminho: Path) -> str:
    return caminho.name[:-len(EXT)] if caminho.name.endswith(EXT) else caminho.stem


def _duracao(segundos: float) -> str:
    minutos = round(segundos / 60)
    if minutos < 1:
        return "menos de 1 min"
    return f"{minutos} min" if minutos < 60 else f"{minutos // 60} h {minutos % 60:02d} min"


class Janela(QMainWindow):
    evento = Signal(str, object)      # ponte segura entre a thread do navegador e a tela

    def __init__(self):
        super().__init__()
        self.resize(1080, 760)
        self.setMinimumSize(900, 600)
        self.passos: list = []
        self.arquivo: Path | None = None          # fluxo aberto
        self.salvo = True
        self.planilha = None
        self.aba = None
        self.arquivo_planilha: Path | None = None
        self.modo = None                          # None, "gravar", "repetir" ou "planilha"
        self.parar = threading.Event()
        self.thread = None
        self.anteriores: list = []
        self.inicio_execucao = 0.0
        self._carregando = False
        self.salvar_ao_fim = False
        self.pasta_execucao: Path | None = None

        # ---------------------------------------------------------- lateral
        rotulo = QLabel("Fluxos salvos")
        self.b_novo = QPushButton("+ Novo", clicked=self.ao_novo, toolTip="Começar um fluxo do zero")
        self.busca = QLineEdit(placeholderText="Buscar fluxo…", clearButtonEnabled=True)
        self.busca.textChanged.connect(self.filtrar)
        self.tabela = QTableWidget(0, 4)
        self.tabela.setHorizontalHeaderLabels(["Fluxo", "Passos", "Excel", "Alterado"])
        cab = self.tabela.horizontalHeader()
        cab.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        cab.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        for c, largura in ((1, 58), (2, 48)):
            cab.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
            self.tabela.setColumnWidth(c, largura)
        self.tabela.verticalHeader().hide()
        self.tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabela.setShowGrid(False)
        self.tabela.setSortingEnabled(True)
        self.tabela.sortByColumn(3, Qt.SortOrder.DescendingOrder)
        self.tabela.setWordWrap(False)
        self.tabela.itemSelectionChanged.connect(self.ao_selecionar_fluxo)
        self.tabela.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tabela.customContextMenuRequested.connect(
            lambda pos: self.menu_fluxo.exec(self.tabela.viewport().mapToGlobal(pos)))
        self.vazio = QLabel("Nenhum fluxo salvo ainda.\nInforme o site e clique em Gravar.",
                            alignment=Qt.AlignmentFlag.AlignCenter, wordWrap=True)

        self.a_renomear = QAction("Renomear…", self, triggered=self.ao_renomear)
        self.a_duplicar = QAction("Duplicar", self, triggered=self.ao_duplicar)
        self.a_excluir = QAction("Mover para a Lixeira…", self, triggered=self.ao_excluir_fluxo)
        self.a_pasta = QAction("Abrir pasta dos fluxos", self, triggered=lambda: self.abrir_pasta(caminhos.FLUXOS))
        self.menu_fluxo = QMenu(self)
        for a in (self.a_renomear, self.a_duplicar, None, self.a_excluir, None, self.a_pasta):
            self.menu_fluxo.addSeparator() if a is None else self.menu_fluxo.addAction(a)
        self.b_importar = QPushButton("Importar", clicked=self.ao_importar,
                                      toolTip="Trazer fluxos recebidos de outra pessoa")
        self.b_exportar = QPushButton("Exportar", clicked=self.ao_exportar,
                                      toolTip="Gerar uma cópia do fluxo para enviar a outra pessoa")
        self.b_mais = QToolButton(text="Mais ▾", popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        self.b_mais.setMenu(self.menu_fluxo)

        lateral = QWidget()
        cl = QVBoxLayout(lateral)
        cl.setContentsMargins(0, 0, 6, 0)
        cl.addLayout(self._linha(rotulo, None, self.b_novo))
        cl.addWidget(self.busca)
        cl.addWidget(self.tabela, 1)
        cl.addWidget(self.vazio, 1)
        cl.addLayout(self._linha(self.b_importar, self.b_exportar, None, self.b_mais))

        # ------------------------------------------------------------ topo
        self.titulo = QLabel()
        fonte = self.titulo.font()
        fonte.setPointSizeF(fonte.pointSizeF() * 1.3)
        fonte.setBold(True)
        self.titulo.setFont(fonte)
        self.situacao = QLabel()
        self.situacao.setEnabled(False)          # texto discreto, na cor do sistema
        self.b_salvar = QPushButton("Salvar", clicked=self.ao_salvar, toolTip="Salvar o fluxo (Ctrl+S)")

        # ------------------------------------------------------------- site
        self.url = QLineEdit(placeholderText="https://sistema.empresa.com.br")
        self.url.editingFinished.connect(self.ao_mudar_site)
        self.usuario = QLineEdit(placeholderText="Só se o site pedir login numa janelinha do navegador")
        self.senha = QLineEdit(echoMode=QLineEdit.EchoMode.Password, placeholderText="Nunca é salva")
        self.navegador = QComboBox()
        self.navegador.addItem("Google Chrome", "chrome")
        self.navegador.addItem("Microsoft Edge", "msedge")
        self.espera = QSpinBox(minimum=2, maximum=120, value=motor.ESPERA_ELEMENTO, suffix=" s")
        self.espera.setToolTip("Se um botão ou campo não aparecer nesse tempo, a linha é marcada com erro e o app "
                               "segue para a próxima. Aumente se o site for lento.")
        self.espera.valueChanged.connect(lambda _: self.alterado())
        form = QFormLayout()
        form.addRow("Endereço", self.url)
        form.addRow("Usuário (opcional)", self.usuario)
        form.addRow("Senha (opcional)", self.senha)
        form.addRow("Navegador", self._linha(self.navegador, 18, QLabel("Esperar cada elemento até"), self.espera, None))

        # ----------------------------------------------------------- passos
        self.b_gravar = QPushButton("Gravar", clicked=self.ao_gravar,
                                    toolTip="Abre o navegador e grava o que você fizer até clicar em Parar")
        self.b_repetir = QPushButton("Repetir 1 vez", clicked=self.ao_repetir,
                                     toolTip="Refaz os passos uma vez (com a 1ª linha do Excel, se houver)")
        self.b_editar = QPushButton("Editar valor", clicked=self.ao_editar)
        self.b_excluir = QPushButton("Excluir passo", clicked=self.ao_excluir)
        self.lista = QListWidget()
        self.lista.currentRowChanged.connect(lambda _: self.atualizar_botoes())
        self.lista.itemDoubleClicked.connect(lambda _: self.ao_editar())

        # --------------------------------------------------------- planilha
        self.r_planilha = QLabel(wordWrap=True)
        self.b_anexar = QPushButton("Anexar Excel", clicked=self.ao_anexar)
        self.b_ligar = QPushButton("Ligar colunas", clicked=self.ao_ligar,
                                   toolTip="Escolher de qual coluna vem cada campo preenchido")
        self.b_modelo = QPushButton("Criar planilha modelo", clicked=self.ao_criar_modelo,
                                    toolTip="Gera um Excel com uma coluna por campo, já ligado ao fluxo")
        self.b_executar = QPushButton("Executar planilha", clicked=self.ao_executar)
        self.progresso = QProgressBar(visible=False, textVisible=False)
        self.eta = QLabel(visible=False)
        self.b_resultados = QPushButton("Abrir resultados", clicked=lambda: self.abrir_pasta(self.pasta_saida()))

        # --------------------------------------------------------- mensagens
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(5000)
        self.log.setMaximumHeight(160)

        direita = QWidget()
        cd = QVBoxLayout(direita)
        cd.setContentsMargins(6, 0, 0, 0)
        cd.addLayout(self._linha(self.titulo, None, self.situacao, self.b_salvar))
        cd.addLayout(form)
        cd.addLayout(self._linha(self.b_gravar, self.b_repetir, None, self.b_editar, self.b_excluir))
        cd.addWidget(QLabel("Passos gravados"))
        cd.addWidget(self.lista, 1)
        cd.addWidget(QLabel("Planilha com os dados"))
        cd.addWidget(self.r_planilha)
        cd.addLayout(self._linha(self.b_anexar, self.b_ligar, self.b_modelo, None, self.b_resultados, self.b_executar))
        cd.addWidget(self.progresso)
        cd.addWidget(self.eta)
        cd.addWidget(QLabel("Mensagens"))
        cd.addWidget(self.log)

        divisor = QSplitter()
        divisor.addWidget(lateral)
        divisor.addWidget(direita)
        divisor.setSizes([320, 760])
        divisor.setChildrenCollapsible(False)
        self.lateral = lateral
        centro = QWidget()
        QVBoxLayout(centro).addWidget(divisor)
        self.setCentralWidget(centro)

        QShortcut(QKeySequence.StandardKey.Save, self, self.ao_salvar)
        QShortcut(QKeySequence.StandardKey.Delete, self.lista, self.ao_excluir, context=Qt.ShortcutContext.WidgetShortcut)
        self.evento.connect(self.ao_receber)
        self.vigia = QFileSystemWatcher([str(caminhos.FLUXOS)], self)
        self.vigia.directoryChanged.connect(lambda _: QTimer.singleShot(300, self.recarregar_lista))
        self.recarregar_lista()
        self.mostrar_planilha()
        self.mostrar_passos()
        self.atualizar_titulo()

    @staticmethod
    def _linha(*itens):
        linha = QHBoxLayout()
        for i in itens:
            if i is None:
                linha.addStretch(1)
            elif isinstance(i, int):
                linha.addSpacing(i)
            else:
                linha.addWidget(i)
        return linha

    # ================================================================ estado
    def pasta_saida(self) -> Path:
        """Pasta da última execução deste fluxo (ou a pasta Resultados, se ainda não houver)."""
        anteriores = caminhos.execucoes_anteriores(self.nome_atual())
        return anteriores[-1] if anteriores else caminhos.RESULTADOS

    def nome_atual(self) -> str:
        return _nome_do_fluxo(self.arquivo) if self.arquivo else "Novo fluxo"

    def atualizar_titulo(self):
        self.titulo.setText(self.nome_atual())
        pendente = not self.salvo and bool(self.passos)
        self.setWindowTitle(f"Gravador Web — {self.nome_atual()}" + (" •" if pendente else ""))
        if self.arquivo:
            self.situacao.setText("Alterações salvas automaticamente" if self.salvo else "Não foi possível salvar")
        else:
            self.situacao.setText("Ainda não salvo" if self.passos else "")

    def atualizar_botoes(self):
        livre = self.modo is None
        i = self.lista.currentRow()
        atual = self.passos[i] if 0 <= i < len(self.passos) else None
        campos, anexada = bool(xl.ligaveis(self.passos)), self.planilha is not None
        self.lateral.setEnabled(livre)
        for c in (self.url, self.usuario, self.senha, self.navegador, self.espera):
            c.setEnabled(livre)
        self.b_gravar.setText("Parar gravação" if self.modo == "gravar" else "Gravar")
        self.b_repetir.setText("Interromper" if self.modo == "repetir" else "Repetir 1 vez")
        self.b_executar.setText("Interromper" if self.modo == "planilha" else "Executar planilha")
        self.b_gravar.setEnabled(livre or self.modo == "gravar")
        self.b_repetir.setEnabled(self.modo == "repetir" or (livre and bool(self.passos)))
        self.b_executar.setEnabled(self.modo == "planilha" or (livre and campos and anexada))
        self.b_salvar.setEnabled(livre and bool(self.passos) and (not self.salvo or not self.arquivo))
        self.b_salvar.setVisible(not self.arquivo or not self.salvo)
        self.b_excluir.setEnabled(livre and atual is not None)
        self.b_editar.setEnabled(livre and atual is not None and atual["acao"] == "preencher"
                                 and not atual.get("coluna"))
        self.b_modelo.setEnabled(livre and campos)
        self.b_anexar.setEnabled(livre and bool(self.passos))
        self.b_ligar.setEnabled(livre and campos and anexada)
        self.b_exportar.setEnabled(bool(self.passos))
        tem = self.arquivo is not None
        for a in (self.a_renomear, self.a_duplicar, self.a_excluir):
            a.setEnabled(tem)

    def mostrar_passos(self, selecionar=-1):
        self.lista.clear()
        for n, p in enumerate(self.passos, 1):
            self.lista.addItem(f"{n}. {descrever_passo(p)}")
        if not self.passos:
            dica = QListWidgetItem("Nenhum passo ainda. Informe o endereço do site e clique em Gravar.")
            dica.setFlags(Qt.ItemFlag.NoItemFlags)
            self.lista.addItem(dica)
        elif selecionar < 0:
            self.lista.scrollToBottom()
        else:
            self.lista.setCurrentRow(min(selecionar, len(self.passos) - 1))
        self.atualizar_botoes()

    def mostrar_planilha(self, erro=None):
        if erro:
            self.r_planilha.setText(erro)
        elif self.planilha:
            ligados = sum(bool(p.get("coluna")) for p in self.passos)
            total = len(xl.ligaveis(self.passos))
            self.r_planilha.setText(f"{self.arquivo_planilha.name}  ·  aba {self.aba}  ·  "
                                    f"{len(self.planilha.linhas)} linha(s)  ·  {ligados} de {total} campo(s) ligado(s)")
        else:
            self.r_planilha.setText("Nenhuma planilha anexada. Os campos podem ser preenchidos por colunas do Excel, "
                                    "uma linha por execução.")
        colorir(self.r_planilha, "erro" if erro else None)

    def escrever(self, texto: str):
        self.log.appendPlainText(texto)

    # ============================================================ salvar
    def alterado(self):
        """Toda mudança vai direto para o arquivo do fluxo, quando ele já tem nome."""
        if self._carregando:
            return
        if self.arquivo:
            self.salvar_em(self.arquivo)
        else:
            self.salvo = False
        self.mostrar_planilha()
        self.atualizar_titulo()
        self.atualizar_botoes()

    def dados_planilha(self):
        if not self.arquivo_planilha:
            return None
        return {"arquivo": caminhos.relativo(self.arquivo_planilha), "aba": self.aba}

    def salvar_em(self, caminho: Path) -> bool:
        try:
            salvar_fluxo(caminho, self.url.text().strip(), self.passos, self.espera.value(),
                               self.dados_planilha())
        except OSError as e:
            self.salvo = False
            QMessageBox.critical(self, "Não consegui salvar", f"{caminho}\n\n{e}")
            return False
        self.salvo = True
        return True

    def pedir_nome(self, titulo, texto, padrao="") -> Path | None:
        while True:
            nome, ok = QInputDialog.getText(self, titulo, texto, QLineEdit.EchoMode.Normal, padrao)
            if not ok:
                return None
            nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", nome).strip(" .")
            nome = re.sub(r"\s+", " ", nome)
            if not nome:
                continue
            destino = caminhos.FLUXOS / f"{nome}{EXT}"
            if destino.exists() and destino != self.arquivo:
                QMessageBox.warning(self, titulo, f'Já existe um fluxo chamado "{nome}". Escolha outro nome.')
                padrao = nome
                continue
            return destino

    def ao_salvar(self) -> bool:
        if not self.passos or self.modo:
            return False
        if self.arquivo:
            ok = self.salvar_em(self.arquivo)
        else:
            sugestao = urlsplit_host(self.url.text()) or "Meu fluxo"
            destino = self.pedir_nome("Salvar fluxo", "Nome do fluxo:", sugestao)
            if not destino or not self.salvar_em(destino):
                return False
            self.arquivo, ok = destino, True
            self.recarregar_lista()
            self.escrever(f'Fluxo "{self.nome_atual()}" salvo. A partir de agora, as alterações são salvas sozinhas.')
        self.atualizar_titulo()
        self.atualizar_botoes()
        return ok

    def pode_descartar(self) -> bool:
        if self.salvo or not self.passos:
            return True
        caixa = QMessageBox(QMessageBox.Icon.Question, "Fluxo não salvo",
                            "Este fluxo ainda não foi salvo. O que deseja fazer?", parent=self)
        salvar = caixa.addButton("Salvar", QMessageBox.ButtonRole.AcceptRole)
        descartar = caixa.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
        caixa.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        caixa.exec()
        if caixa.clickedButton() is salvar:
            return self.ao_salvar()
        return caixa.clickedButton() is descartar

    # ======================================================= lista de fluxos
    def recarregar_lista(self):
        linhas = []
        for f in caminhos.FLUXOS.glob(f"*{EXT}"):
            try:
                d = ler_fluxo(f)
                passos, excel = len(d["passos"]), "Ligado" if any(p.get("coluna") for p in d["passos"]) else "—"
            except ErroRotina:
                passos, excel = -1, "inválido"
            try:
                quando = f.stat().st_mtime
            except OSError:
                continue
            linhas.append((f, passos, excel, quando))
        self.tabela.blockSignals(True)
        self.tabela.setSortingEnabled(False)
        self.tabela.setRowCount(len(linhas))
        for r, (f, passos, excel, quando) in enumerate(linhas):
            nome = _nome_do_fluxo(f)
            self.tabela.setItem(r, 0, _item(nome, nome.lower(), f))
            self.tabela.setItem(r, 1, _item(passos if passos >= 0 else "?", passos))
            self.tabela.setItem(r, 2, _item("✓" if excel == "Ligado" else excel, excel))
            self.tabela.item(r, 2).setToolTip("Campos ligados a colunas do Excel" if excel == "Ligado" else "")
            self.tabela.setItem(r, 3, _item(datetime.fromtimestamp(quando).strftime("%d/%m %H:%M"), quando))
            self.tabela.item(r, 0).setToolTip(str(f))
        self.tabela.setSortingEnabled(True)
        self.tabela.clearSelection()
        for r in range(self.tabela.rowCount()):
            if self.arquivo and self.tabela.item(r, 0).data(Qt.ItemDataRole.UserRole) == str(self.arquivo):
                self.tabela.selectRow(r)
        self.tabela.blockSignals(False)
        self.tabela.setVisible(bool(linhas))
        self.vazio.setVisible(not linhas)
        self.filtrar(self.busca.text())

    def filtrar(self, texto):
        chave = xl.normalizar(texto)
        for r in range(self.tabela.rowCount()):
            self.tabela.setRowHidden(r, chave not in xl.normalizar(self.tabela.item(r, 0).text()))

    def fluxo_selecionado(self) -> Path | None:
        linhas = self.tabela.selectionModel().selectedRows()
        return Path(self.tabela.item(linhas[0].row(), 0).data(Qt.ItemDataRole.UserRole)) if linhas else None

    def ao_selecionar_fluxo(self):
        caminho = self.fluxo_selecionado()
        if not caminho or caminho == self.arquivo:
            return
        if not self.pode_descartar():
            self.recarregar_lista()         # volta a seleção para o fluxo aberto
            return
        self.carregar(caminho)

    def carregar(self, caminho: Path):
        try:
            dados = ler_fluxo(caminho)
        except ErroRotina as e:
            QMessageBox.critical(self, "Não consegui abrir", str(e))
            self.recarregar_lista()
            return
        self._carregando = True
        try:
            self.arquivo, self.passos, self.salvo = caminho, dados["passos"], True
            self.url.setText(dados["url"])
            self.espera.setValue(dados["espera"])
            self.planilha = self.aba = self.arquivo_planilha = None
            erro = None
            if dados["planilha"]:
                destino = caminhos.resolver(dados["planilha"]["arquivo"])
                erro = self.anexar(destino, dados["planilha"].get("aba"), silencioso=True)
        finally:
            self._carregando = False
        self.mostrar_passos(0)
        self.mostrar_planilha(erro)
        self.atualizar_titulo()
        self.escrever(f'Fluxo "{self.nome_atual()}" aberto ({len(self.passos)} passos).')

    def ao_novo(self):
        if self.modo or not self.pode_descartar():
            return
        self._carregando = True
        self.arquivo, self.passos, self.salvo = None, [], True
        self.planilha = self.aba = self.arquivo_planilha = None
        self.url.clear()
        self.espera.setValue(motor.ESPERA_ELEMENTO)
        self._carregando = False
        self.tabela.clearSelection()
        self.mostrar_passos()
        self.mostrar_planilha()
        self.atualizar_titulo()
        self.url.setFocus()

    def _destino_livre(self, nome: str) -> Path:
        destino, n = caminhos.FLUXOS / f"{nome}{EXT}", 2
        while destino.exists():
            destino, n = caminhos.FLUXOS / f"{nome} ({n}){EXT}", n + 1
        return destino

    def ao_renomear(self):
        if not self.arquivo:
            return
        destino = self.pedir_nome("Renomear fluxo", "Novo nome:", self.nome_atual())
        if not destino or destino == self.arquivo:
            return
        try:
            self.arquivo.rename(destino)
        except OSError as e:
            QMessageBox.critical(self, "Não consegui renomear", str(e))
            return
        self.arquivo = destino
        self.recarregar_lista()
        self.atualizar_titulo()

    def ao_duplicar(self):
        if not self.arquivo or not self.pode_descartar():
            return
        destino = self._destino_livre(f"{self.nome_atual()} (cópia)")
        shutil.copy2(self.arquivo, destino)
        self.recarregar_lista()
        self.carregar(destino)
        self.recarregar_lista()

    def ao_excluir_fluxo(self):
        if not self.arquivo:
            return
        r = QMessageBox.question(self, "Excluir fluxo", f'Mover o fluxo "{self.nome_atual()}" para a Lixeira?\n\n'
                                 "Planilhas e arquivos baixados não são afetados.")
        if r != QMessageBox.StandardButton.Yes:
            return
        resultado = QFile.moveToTrash(str(self.arquivo))
        if not (resultado[0] if isinstance(resultado, tuple) else resultado):
            QMessageBox.critical(self, "Não consegui excluir", "O arquivo não pôde ir para a Lixeira.")
            return
        self.salvo = True
        self.ao_novo()
        self.recarregar_lista()

    def ao_importar(self):
        arquivos, _ = QFileDialog.getOpenFileNames(self, "Importar fluxos", str(Path.home() / "Downloads"),
                                                   "Fluxos do Gravador Web (*.json)")
        ultimo, falhas = None, []
        for a in map(Path, arquivos):
            try:
                dados = ler_fluxo(a)
                ultimo = self._destino_livre(_nome_do_fluxo(a))
                salvar_fluxo(ultimo, dados["url"], dados["passos"], dados["espera"])   # sem a planilha de quem enviou
            except (ErroRotina, OSError) as e:
                falhas.append(f"{a.name}: {e}")
        if falhas:
            QMessageBox.warning(self, "Alguns arquivos não foram importados", "\n".join(falhas))
        if ultimo and self.pode_descartar():
            self.recarregar_lista()
            self.carregar(ultimo)
            self.recarregar_lista()

    def ao_exportar(self):
        padrao = Path.home() / "Desktop" / f"{self.nome_atual()}{EXT}"
        caminho, _ = QFileDialog.getSaveFileName(self, "Exportar fluxo", str(padrao), "Fluxo do Gravador Web (*.json)")
        if not caminho:
            return
        try:
            salvar_fluxo(caminho, self.url.text().strip(), self.passos, self.espera.value())
        except OSError as e:
            QMessageBox.critical(self, "Não consegui exportar", str(e))
            return
        self.escrever(f"Fluxo exportado para {caminho}. Senhas e dados do Excel não vão junto; "
                      "valores fixos digitados na gravação, sim.")

    # ============================================================ execução
    def iniciar(self, modo, passos=None, linhas=None):
        try:
            url = normalizar_url(self.url.text()) if self.url.text().strip() else ""
        except ErroRotina:
            url = ""
        if not url:
            QMessageBox.warning(self, "Endereço do site", "Informe um endereço de site válido.")
            self.url.setFocus()
            return False
        if url != self.url.text():
            self.url.setText(url)
            self.alterado()
        self.parar.clear()
        self.modo = modo
        pasta = caminhos.pasta_da_execucao(self.nome_atual())
        self.pasta_execucao = pasta
        sessao = motor.Sessao(url, self.usuario.text().strip(), self.senha.text(), self.navegador.currentData(),
                              pasta, self.evento.emit, self.parar, espera=self.espera.value(),
                              pasta_diagnostico=pasta)

        def trabalho():
            try:
                if modo == "gravar":
                    self.evento.emit("gravado", motor.gravar(sessao))
                elif modo == "planilha":
                    anteriores = caminhos.execucoes_anteriores(self.nome_atual())
                    anteriores = [p for p in anteriores if p != pasta]
                    self.evento.emit("planilha", motor.executar_linhas(sessao, linhas, anteriores))
                else:
                    self.evento.emit("repetido", motor.repetir(sessao, passos))
            except Cancelado:
                self.evento.emit("log", "Interrompido.")
            except ErroRotina as e:
                self.evento.emit("erro", str(e))
            except Exception as e:  # noqa: BLE001 - nada pode falhar em silêncio
                self.evento.emit("log", traceback.format_exc())
                self.evento.emit("erro", f"Erro inesperado: {e}")
            finally:
                self.evento.emit("fim", None)

        self.thread = threading.Thread(target=trabalho, daemon=True)
        self.thread.start()
        self.atualizar_botoes()
        return True

    def ao_receber(self, tipo, dado):
        if tipo == "log":
            self.escrever(dado)
        elif tipo == "passos":
            self.passos = dado
            self.mostrar_passos()
        elif tipo == "gravado":
            self.ao_terminar_gravacao(dado)
        elif tipo == "andamento":
            self.lista.setCurrentRow(dado)
        elif tipo == "progresso":
            self.mostrar_progresso(*dado)
        elif tipo == "planilha":
            self.ao_terminar_planilha(dado)
        elif tipo == "repetido":
            self.escrever(f"Rotina repetida com sucesso. {len(dado)} arquivo(s) baixado(s).")
        elif tipo == "erro":
            self.escrever(dado)
            QMessageBox.critical(self, "Não deu certo", dado)
        elif tipo == "fim":
            self.modo = None
            self.progresso.hide()
            self.eta.hide()
            self.atualizar_botoes()
            if self.salvar_ao_fim:
                self.salvar_ao_fim = False
                self.ao_salvar()
            self.fechar_pasta_execucao()

    def fechar_pasta_execucao(self):
        """Apaga a pasta da execução se nada foi salvo nela; senão, informa onde está."""
        pasta, self.pasta_execucao = self.pasta_execucao, None
        if not pasta or not pasta.is_dir():
            return
        try:
            pasta.rmdir()                     # só funciona se estiver vazia
            return
        except OSError:
            pass
        # Gravação de um fluxo novo: o nome só é escolhido no fim
        certo = caminhos.pasta_da_execucao(self.nome_atual()).name
        certo = pasta.name[:16] + certo[16:]          # mantém o horário de início
        if certo != pasta.name and not (pasta.parent / certo).exists():
            try:
                pasta = pasta.rename(pasta.parent / certo)
            except OSError:
                pass
        self.escrever(f"Arquivos desta execução: {pasta}")

    def mostrar_progresso(self, feitas, total):
        self.progresso.setMaximum(total)
        self.progresso.setValue(feitas)
        texto = f"Linha {min(feitas + 1, total)} de {total}" if feitas < total else f"{total} de {total} linhas"
        if 0 < feitas < total:
            restante = (time.monotonic() - self.inicio_execucao) / feitas * (total - feitas)
            texto += "  ·  " + (f"faltam cerca de {_duracao(restante)}" if restante >= 60 else "termina em menos de 1 min")
        self.eta.setText(texto)

    def ao_gravar(self):
        if self.modo == "gravar":
            self.parar.set()
            self.b_gravar.setEnabled(False)
            return
        if self.passos:
            r = QMessageBox.question(self, "Gravar de novo",
                                     f"Gravar de novo substitui os {len(self.passos)} passos deste fluxo, inclusive "
                                     "as ligações com o Excel. Continuar?")
            if r != QMessageBox.StandardButton.Yes:
                return
        self.anteriores = self.passos
        self.passos = []
        self.mostrar_passos()
        if not self.iniciar("gravar"):
            self.passos = self.anteriores
            self.mostrar_passos(0)

    def ao_terminar_gravacao(self, passos):
        if not passos:
            self.passos = self.anteriores
            self.mostrar_passos(0)
            self.escrever("Nenhum passo foi gravado; o fluxo continua como estava.")
            return
        self.passos = passos
        self.mostrar_passos()
        self.escrever(f"Gravação encerrada com {len(passos)} passo(s).")
        self.salvo = False
        self.salvar_ao_fim = True             # o navegador ainda está fechando; salva no evento "fim"

    def ao_repetir(self):
        if self.modo == "repetir":
            self.parar.set()
            self.b_repetir.setEnabled(False)
            return
        passos = [dict(p) for p in self.passos]
        if any(p.get("coluna") and p["valor"] is None for p in passos):
            if not self.planilha:
                QMessageBox.information(self, "Falta a planilha", "Este fluxo usa dados do Excel. Anexe a planilha: "
                                        "o Repetir usa a primeira linha dela.")
                return
            try:
                item = xl.preparar(passos, xl.ler(self.arquivo_planilha, self.aba))[0]
                if item["erro"]:
                    raise ErroRotina(f'Linha {item["linha"]}: {item["erro"]}')
            except ErroRotina as e:
                QMessageBox.critical(self, "Planilha", str(e))
                return
            passos = item["passos"]
        if self.pedir_senhas(passos):
            self.iniciar("repetir", passos)

    def pedir_senhas(self, passos) -> bool:
        for p in passos:
            if p.get("sensivel") and p["valor"] is None:
                valor, ok = QInputDialog.getText(self, "Senha", f'Senha para o campo "{p["alvo"]["nome"]}":',
                                                 QLineEdit.EchoMode.Password)
                if not ok:
                    return False
                p["valor"] = valor
        return True

    def ao_mudar_site(self):
        if self.url.isModified():
            self.url.setModified(False)
            self.alterado()

    def ao_editar(self):
        i = self.lista.currentRow()
        if not self.b_editar.isEnabled() or i < 0:
            return
        p = self.passos[i]
        modo = QLineEdit.EchoMode.Password if p.get("sensivel") else QLineEdit.EchoMode.Normal
        valor, ok = QInputDialog.getText(self, "Editar valor", p["alvo"]["nome"], modo,
                                         "" if p.get("sensivel") else p["valor"])
        if ok:
            p["valor"] = valor
            self.mostrar_passos(i)
            self.alterado()

    def ao_excluir(self):
        i = self.lista.currentRow()
        if self.b_excluir.isEnabled() and 0 <= i < len(self.passos):
            del self.passos[i]
            self.mostrar_passos(i)
            self.alterado()

    # ============================================================ planilha
    def ao_criar_modelo(self):
        padrao = caminhos.PLANILHAS / f"{self.nome_atual()}.xlsx"
        caminho, _ = QFileDialog.getSaveFileName(self, "Criar planilha modelo", str(padrao), "Excel (*.xlsx)")
        if not caminho:
            return
        try:
            ligacao = xl.criar_modelo(caminho, self.passos)
        except (ErroRotina, OSError) as e:
            QMessageBox.critical(self, "Não consegui criar", str(e))
            return
        for i, titulo in ligacao.items():
            if not self.passos[i].get("coluna"):
                self.passos[i].update(coluna=titulo, formato=xl.COMO_ESTA, obrigatoria=False)
        self.anexar(caminho, "Dados", silencioso=True)
        self.mostrar_passos(0)
        self.alterado()
        self.escrever("Planilha modelo criada e anexada. Preencha uma linha por solicitação, salve no Excel e "
                      "clique em Executar planilha.")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(caminho)))

    def ao_anexar(self):
        inicio = self.arquivo_planilha.parent if self.arquivo_planilha else caminhos.PLANILHAS
        caminho, _ = QFileDialog.getOpenFileName(self, "Anexar Excel", str(inicio), "Excel (*.xlsx *.xlsm)")
        if not caminho:
            return
        erro = self.anexar(caminho)
        if erro:
            QMessageBox.critical(self, "Planilha", erro)
            return
        self.alterado()
        colunas = {self.passos[i].get("coluna") for i in xl.ligaveis(self.passos)} - {None}
        if xl.ligaveis(self.passos) and (not colunas or not colunas <= set(self.planilha.titulos)):
            self.ao_ligar()

    def anexar(self, caminho, aba=None, silencioso=False) -> str | None:
        """Lê a planilha. Devolve a mensagem de erro, se houver."""
        caminho = Path(caminho)
        try:
            abas = xl.abas(caminho)
            if aba not in abas:
                aba = abas[0]
                if len(abas) > 1 and not silencioso:
                    aba, ok = QInputDialog.getItem(self, "Aba", "Em qual aba estão os dados?", abas, 0, False)
                    if not ok:
                        return None if self.planilha else "Nenhuma aba escolhida."
            self.planilha = xl.ler(caminho, aba)
        except ErroRotina as e:
            if silencioso:
                self.arquivo_planilha, self.aba = caminho, aba     # mantém a referência para tentar de novo
                self.planilha = None
                return f"Não consegui abrir a planilha {caminho.name}: {e} Clique em Anexar Excel."
            return str(e)
        self.arquivo_planilha, self.aba = caminho, aba
        self.mostrar_planilha()
        self.atualizar_botoes()
        return None

    def ao_ligar(self) -> bool:
        dialogo = DialogoColunas(self, self.passos, self.planilha)
        if dialogo.exec() != QDialog.DialogCode.Accepted:
            return False
        dialogo.aplicar()
        self.mostrar_passos(0)
        self.alterado()
        return True

    def ao_executar(self):
        if self.modo == "planilha":
            self.parar.set()
            self.b_executar.setEnabled(False)
            return
        if not any(p.get("coluna") for p in self.passos):
            QMessageBox.information(self, "Ligar colunas", "Nenhum campo está ligado ao Excel. "
                                    "Clique em Ligar colunas primeiro.")
            return
        senhas = [dict(p) for p in self.passos]
        if not self.pedir_senhas(senhas):
            return
        try:
            # Lê de novo: a pessoa pode ter alterado a planilha depois de anexar
            self.planilha = xl.ler(self.arquivo_planilha, self.aba)
            linhas = xl.preparar(senhas, self.planilha)
            anteriores = caminhos.execucoes_anteriores(self.nome_atual())
            prontas = sum(motor.concluida(anteriores, i) for i in linhas)
        except ErroRotina as e:
            QMessageBox.critical(self, "Planilha", str(e))
            return
        self.mostrar_planilha()
        faltam = len(linhas) - prontas
        texto = f"Linhas na planilha: {len(linhas)}\nJá concluídas (serão puladas): {prontas}\nA executar: {faltam}"
        if not any(p.get("baixa_arquivo") for p in self.passos):
            texto += "\n\nAtenção: se uma linha falhar no meio, ela será refeita desde o início na próxima execução. " \
                     "Se a rotina cadastra ou altera algo, confira essas linhas no sistema antes."
        if faltam == 0:
            QMessageBox.information(self, "Executar planilha", texto + "\n\nNão há nada a executar.")
            return
        r = QMessageBox.question(self, "Executar planilha", texto + "\n\nComeçar agora?")
        if r != QMessageBox.StandardButton.Yes:
            return
        self.inicio_execucao = time.monotonic()
        self.mostrar_progresso(0, len(linhas))
        self.progresso.show()
        self.eta.show()
        self.escrever(f"Executando {faltam} linha(s).")
        self.iniciar("planilha", linhas=linhas)

    def ao_terminar_planilha(self, total):
        texto = f'Concluídas: {total["ok"]}   ·   Com erro: {total["erro"]}   ·   Já estavam prontas: {total["pulada"]}'
        self.escrever("Fim da planilha. " + texto)
        caixa = QMessageBox(QMessageBox.Icon.Information, "Fim da planilha",
                            texto + ("\n\nOs erros estão no log (arquivo .csv) da pasta de resultados."
                                     if total["erro"] else ""), parent=self)
        abrir = caixa.addButton("Abrir resultados", QMessageBox.ButtonRole.AcceptRole)
        caixa.addButton("Fechar", QMessageBox.ButtonRole.RejectRole)
        caixa.exec()
        if caixa.clickedButton() is abrir:
            self.abrir_pasta(self.pasta_saida())

    def abrir_pasta(self, pasta: Path):
        pasta.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(pasta)))

    def closeEvent(self, evento):
        if self.modo:
            r = QMessageBox.question(self, "Sair", "Há uma execução em andamento. Interromper e sair?")
            if r != QMessageBox.StandardButton.Yes:
                evento.ignore()
                return
        elif not self.pode_descartar():
            evento.ignore()
            return
        self.parar.set()
        if self.thread:
            self.thread.join(5)
        evento.accept()


def urlsplit_host(url: str) -> str:
    """Sugere um nome de fluxo a partir do endereço."""
    m = re.search(r"//([^/:]+)", url or "")
    return m.group(1).split(".")[0].capitalize() if m else ""


def main():
    import sys

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    if sys.platform == "win32":
        import ctypes
        # Faz o Windows mostrar o ícone do app na barra de tarefas, e não o do Python
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GravadorWeb.App")
    app = QApplication(sys.argv)            # estilo nativo: acompanha o tema claro/escuro do sistema
    app.setApplicationName("Gravador Web")
    app.setWindowIcon(QIcon(str(caminhos.ICONE)))
    avisos = caminhos.preparar()
    janela = Janela()
    for aviso in avisos:
        janela.escrever(aviso)
    janela.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
