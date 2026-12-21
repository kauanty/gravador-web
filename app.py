"""Interface do Gravador Web (protótipo)."""
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import motor
import planilha as xl

PASTA = Path.home() / "GravadorWeb"
FILTRO = "Fluxo do Gravador Web (*.fluxo.json)"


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
            aviso.setStyleSheet("color: #b00020")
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
            except motor.ErroRotina as e:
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


class Janela(QMainWindow):
    evento = Signal(str, object)      # ponte segura entre a thread do navegador e a tela

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Gravador Web")
        self.resize(820, 760)
        self.passos: list = []
        self.modo = None              # None, "gravar", "repetir" ou "planilha"
        self.planilha = None
        self.aba = None
        self.pasta_saida = PASTA
        self.parar = threading.Event()
        self.thread = None
        self.salvo = True

        self.url = QLineEdit(placeholderText="https://sistema.empresa.com.br")
        self.usuario = QLineEdit(placeholderText="Deixe em branco se o site não pedir login")
        self.senha = QLineEdit(echoMode=QLineEdit.EchoMode.Password, placeholderText="Deixe em branco se o site não pedir login (nunca é salva)")
        self.navegador = QComboBox()
        self.navegador.addItem("Microsoft Edge", "msedge")
        self.navegador.addItem("Google Chrome", "chrome")
        formulario = QFormLayout()
        formulario.addRow("Site", self.url)
        formulario.addRow("Usuário (opcional)", self.usuario)
        formulario.addRow("Senha (opcional)", self.senha)
        formulario.addRow("Navegador", self.navegador)

        self.b_gravar = QPushButton("Gravar", clicked=self.ao_gravar)
        self.b_repetir = QPushButton("Repetir", clicked=self.ao_repetir)
        self.b_abrir = QPushButton("Abrir fluxo", clicked=self.ao_abrir)
        self.b_salvar = QPushButton("Salvar fluxo", clicked=self.ao_salvar)
        self.b_pasta = QPushButton("Abrir pasta dos arquivos", clicked=self.ao_abrir_pasta)
        self.b_editar = QPushButton("Editar valor", clicked=self.ao_editar)
        self.b_excluir = QPushButton("Excluir passo", clicked=self.ao_excluir)

        self.b_anexar = QPushButton("Anexar Excel", clicked=self.ao_anexar)
        self.b_ligar = QPushButton("Ligar colunas", clicked=self.ao_ligar)
        self.b_executar = QPushButton("Executar planilha", clicked=self.ao_executar)
        self.b_modelo = QPushButton("Criar planilha modelo", clicked=self.ao_criar_modelo)
        self.r_planilha = QLabel("Nenhuma planilha anexada")
        self.progresso = QProgressBar(visible=False, format="%v de %m linhas")

        self.lista = QListWidget()
        self.lista.currentRowChanged.connect(lambda _: self.atualizar_botoes())
        self.lista.itemDoubleClicked.connect(lambda _: self.ao_editar())
        self.log = QPlainTextEdit(readOnly=True, maximumHeight=130)

        topo = QVBoxLayout()
        topo.addLayout(formulario)
        topo.addLayout(self._linha(self.b_gravar, self.b_repetir, None, self.b_abrir, self.b_salvar))
        topo.addWidget(QLabel("Passos gravados"))
        topo.addWidget(self.lista, 1)
        topo.addLayout(self._linha(self.b_editar, self.b_excluir, None, self.b_pasta))
        topo.addWidget(QLabel("Planilha com os dados"))
        topo.addLayout(self._linha(self.b_anexar, self.b_ligar, self.b_executar, None, self.b_modelo))
        topo.addWidget(self.r_planilha)
        topo.addWidget(self.progresso)
        topo.addWidget(QLabel("Mensagens"))
        topo.addWidget(self.log)
        centro = QWidget()
        centro.setLayout(topo)
        self.setCentralWidget(centro)

        self.evento.connect(self.ao_receber)
        self.atualizar_botoes()

    @staticmethod
    def _linha(*itens):
        linha = QHBoxLayout()
        for i in itens:
            linha.addStretch(1) if i is None else linha.addWidget(i)
        return linha

    # ---------------------------------------------------------------- estado
    def atualizar_botoes(self):
        livre = self.modo is None
        i = self.lista.currentRow()
        atual = self.passos[i] if 0 <= i < len(self.passos) else None
        for c in (self.url, self.usuario, self.senha, self.navegador, self.b_abrir):
            c.setEnabled(livre)
        self.b_gravar.setText("Parar gravação" if self.modo == "gravar" else "Gravar")
        self.b_repetir.setText("Interromper" if self.modo == "repetir" else "Repetir")
        self.b_gravar.setEnabled(livre or self.modo == "gravar")
        self.b_repetir.setEnabled(self.modo == "repetir" or (livre and bool(self.passos)))
        self.b_salvar.setEnabled(livre and bool(self.passos))
        self.b_excluir.setEnabled(livre and atual is not None)
        self.b_editar.setEnabled(livre and atual is not None and atual["acao"] == "preencher"
                                 and not atual.get("coluna"))
        campos, anexada = bool(xl.ligaveis(self.passos)), self.planilha is not None
        self.b_modelo.setEnabled(livre and campos)
        self.b_anexar.setEnabled(livre and bool(self.passos))
        self.b_ligar.setEnabled(livre and campos and anexada)
        self.b_executar.setText("Interromper" if self.modo == "planilha" else "Executar planilha")
        self.b_executar.setEnabled(self.modo == "planilha" or (livre and campos and anexada))

    def mostrar_passos(self, selecionar=-1):
        self.lista.clear()
        self.lista.addItems([f"{n}. {motor.descrever_passo(p)}" for n, p in enumerate(self.passos, 1)])
        if selecionar < 0:
            self.lista.scrollToBottom()
        else:
            self.lista.setCurrentRow(min(selecionar, len(self.passos) - 1))
        self.atualizar_botoes()

    def pode_descartar(self) -> bool:
        if self.salvo or not self.passos:
            return True
        r = QMessageBox.question(self, "Rotina não salva", "A rotina atual ainda não foi salva. Descartar?")
        return r == QMessageBox.StandardButton.Yes

    # --------------------------------------------------------------- execução
    def iniciar(self, modo, passos=None, linhas=None):
        try:
            url = motor.normalizar_url(self.url.text()) if self.url.text().strip() else ""
        except (motor.ErroRotina, ValueError):
            url = ""
        if not url:
            QMessageBox.warning(self, "Site", "Informe um endereço de site válido.")
            return
        self.url.setText(url)
        self.parar.clear()
        self.modo = modo
        sessao = motor.Sessao(url, self.usuario.text().strip(), self.senha.text(), self.navegador.currentData(),
                              self.pasta_saida if modo == "planilha" else PASTA, self.evento.emit, self.parar)

        def trabalho():
            try:
                if modo == "gravar":
                    self.evento.emit("gravado", motor.gravar(sessao))
                elif modo == "planilha":
                    self.evento.emit("planilha", motor.executar_linhas(sessao, linhas))
                else:
                    self.evento.emit("repetido", motor.repetir(sessao, passos))
            except motor.Cancelado:
                self.evento.emit("log", "Interrompido.")
            except motor.ErroRotina as e:
                self.evento.emit("erro", str(e))
            except Exception as e:  # noqa: BLE001 - nada pode falhar em silêncio
                self.evento.emit("log", traceback.format_exc())
                self.evento.emit("erro", f"Erro inesperado: {e}")
            finally:
                self.evento.emit("fim", None)

        self.thread = threading.Thread(target=trabalho, daemon=True)
        self.thread.start()
        self.atualizar_botoes()

    def ao_receber(self, tipo, dado):
        if tipo == "log":
            self.log.appendPlainText(dado)
        elif tipo in ("passos", "gravado"):
            self.passos = dado
            self.salvo = not dado
            self.mostrar_passos()
            if tipo == "gravado":
                self.log.appendPlainText(f"Gravação encerrada com {len(dado)} passo(s).")
        elif tipo == "andamento":
            self.lista.setCurrentRow(dado)
        elif tipo == "progresso":
            self.progresso.setMaximum(dado[1])
            self.progresso.setValue(dado[0])
        elif tipo == "planilha":
            texto = f'Concluídas: {dado["ok"]}. Com erro: {dado["erro"]}. Já estavam prontas: {dado["pulada"]}.'
            self.log.appendPlainText("Fim da planilha. " + texto)
            QMessageBox.information(self, "Fim da planilha", f"{texto}\n\nArquivos e log em:\n{self.pasta_saida}")
        elif tipo == "repetido":
            self.log.appendPlainText(f"Rotina repetida com sucesso. {len(dado)} arquivo(s) baixado(s).")
        elif tipo == "erro":
            self.log.appendPlainText(dado)
            QMessageBox.critical(self, "Não deu certo", dado)
        elif tipo == "fim":
            self.modo = None
            self.progresso.hide()
            self.atualizar_botoes()

    # ----------------------------------------------------------------- botões
    def ao_gravar(self):
        if self.modo == "gravar":
            self.parar.set()
            self.b_gravar.setEnabled(False)
        elif self.pode_descartar():
            self.passos = []
            self.mostrar_passos()
            self.iniciar("gravar")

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
                item = xl.preparar(passos, self.planilha)[0]
                if item["erro"]:
                    raise motor.ErroRotina(f'Linha {item["linha"]}: {item["erro"]}')
            except motor.ErroRotina as e:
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

    # ---------------------------------------------------------------- planilha
    def ao_criar_modelo(self):
        PASTA.mkdir(parents=True, exist_ok=True)
        caminho, _ = QFileDialog.getSaveFileName(self, "Criar planilha modelo", str(PASTA / "dados.xlsx"),
                                                 "Excel (*.xlsx)")
        if not caminho:
            return
        try:
            ligacao = xl.criar_modelo(caminho, self.passos)
        except (motor.ErroRotina, OSError) as e:
            QMessageBox.critical(self, "Não consegui criar", str(e))
            return
        for i, titulo in ligacao.items():
            if not self.passos[i].get("coluna"):
                self.passos[i].update(coluna=titulo, formato=xl.COMO_ESTA, obrigatoria=False)
        self.salvo = False
        self.mostrar_passos(0)
        self.log.appendPlainText(f"Planilha modelo criada em {caminho}. Preencha uma linha por solicitação e "
                                 "clique em Anexar Excel. As colunas já estão ligadas.")

    def ao_anexar(self):
        caminho, _ = QFileDialog.getOpenFileName(self, "Anexar Excel", "", "Excel (*.xlsx *.xlsm)")
        if caminho:
            self.anexar(caminho)

    def anexar(self, caminho):
        try:
            abas = xl.abas(caminho)
            aba = abas[0]
            if len(abas) > 1:
                aba, ok = QInputDialog.getItem(self, "Aba", "Em qual aba estão os dados?", abas, 0, False)
                if not ok:
                    return
            self.planilha = xl.ler(caminho, aba)
        except motor.ErroRotina as e:
            QMessageBox.critical(self, "Planilha", str(e))
            return
        self.aba = aba
        self.pasta_saida = PASTA / Path(caminho).stem
        self.r_planilha.setText(f"{Path(caminho).name} ({aba}): {len(self.planilha.linhas)} linha(s)")
        self.atualizar_botoes()
        colunas = {self.passos[i].get("coluna") for i in xl.ligaveis(self.passos)} - {None}
        if xl.ligaveis(self.passos) and (not colunas or not colunas <= set(self.planilha.titulos)):
            self.ao_ligar()

    def ao_ligar(self) -> bool:
        dialogo = DialogoColunas(self, self.passos, self.planilha)
        if dialogo.exec() != QDialog.DialogCode.Accepted:
            return False
        dialogo.aplicar()
        self.salvo = False
        self.mostrar_passos(0)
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
            self.planilha = xl.ler(self.planilha.caminho, self.aba)
            linhas = xl.preparar(senhas, self.planilha)
            prontas = sum(motor.concluida(self.pasta_saida, i) for i in linhas)
        except motor.ErroRotina as e:
            QMessageBox.critical(self, "Planilha", str(e))
            return
        texto = f"Linhas na planilha: {len(linhas)}\nJá concluídas (serão puladas): {prontas}\n" \
                f"A executar: {len(linhas) - prontas}\n\nArquivos em:\n{self.pasta_saida}"
        if not any(p.get("baixa_arquivo") for p in self.passos):
            texto += "\n\nAtenção: se uma linha falhar no meio, ela será refeita desde o início na próxima execução. " \
                     "Se a rotina cadastra ou altera algo, confira essas linhas no sistema antes."
        caixa = QMessageBox(QMessageBox.Icon.Question, "Executar planilha", texto, parent=self)
        executar = caixa.addButton("Executar", QMessageBox.ButtonRole.AcceptRole)
        outra = caixa.addButton("Escolher outra pasta", QMessageBox.ButtonRole.ActionRole)
        caixa.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        caixa.exec()
        if caixa.clickedButton() is outra:
            pasta = QFileDialog.getExistingDirectory(self, "Onde salvar os arquivos", str(Path.home()))
            if pasta:
                self.pasta_saida = Path(pasta)
                self.ao_executar()
        elif caixa.clickedButton() is executar:
            self.progresso.setMaximum(len(linhas))
            self.progresso.setValue(0)
            self.progresso.show()
            self.iniciar("planilha", linhas=linhas)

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
            self.salvo = False
            self.mostrar_passos(i)

    def ao_excluir(self):
        i = self.lista.currentRow()
        if i >= 0:
            del self.passos[i]
            self.salvo = False
            self.mostrar_passos(i)

    def ao_salvar(self):
        PASTA.mkdir(parents=True, exist_ok=True)
        caminho, _ = QFileDialog.getSaveFileName(self, "Salvar fluxo", str(PASTA / "rotina.fluxo.json"), FILTRO)
        if not caminho:
            return
        try:
            motor.salvar_fluxo(caminho, self.url.text(), self.passos)
        except OSError as e:
            QMessageBox.critical(self, "Não consegui salvar", str(e))
            return
        self.salvo = True
        self.log.appendPlainText(f"Fluxo salvo em {caminho}")

    def ao_abrir(self):
        if not self.pode_descartar():
            return
        caminho, _ = QFileDialog.getOpenFileName(self, "Abrir fluxo", str(PASTA), FILTRO)
        if not caminho:
            return
        try:
            url, self.passos = motor.abrir_fluxo(caminho)
        except motor.ErroRotina as e:
            QMessageBox.critical(self, "Não consegui abrir", str(e))
            return
        self.url.setText(url)
        self.salvo = True
        self.mostrar_passos()

    def ao_abrir_pasta(self):
        pasta = self.pasta_saida if self.pasta_saida.is_dir() else PASTA
        pasta.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(pasta)))

    def closeEvent(self, evento):
        if self.modo is None and not self.pode_descartar():
            evento.ignore()
            return
        self.parar.set()
        if self.thread:
            self.thread.join(5)
        evento.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    janela = Janela()
    janela.show()
    sys.exit(app.exec())
