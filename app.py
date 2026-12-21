"""Interface do Gravador Web (protótipo)."""
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

import motor

PASTA = Path.home() / "GravadorWeb"
FILTRO = "Fluxo do Gravador Web (*.fluxo.json)"


class Janela(QMainWindow):
    evento = Signal(str, object)      # ponte segura entre a thread do navegador e a tela

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Gravador Web - protótipo")
        self.resize(760, 680)
        self.passos: list = []
        self.modo = None              # None, "gravar" ou "repetir"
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
        self.b_editar.setEnabled(livre and atual is not None and atual["acao"] == "preencher")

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
    def iniciar(self, modo):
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
                              PASTA, self.evento.emit, self.parar)
        passos = [dict(p) for p in self.passos]

        def trabalho():
            try:
                if modo == "gravar":
                    self.evento.emit("gravado", motor.gravar(sessao))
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
        elif tipo == "repetido":
            self.log.appendPlainText(f"Rotina repetida com sucesso. {len(dado)} arquivo(s) baixado(s).")
        elif tipo == "erro":
            self.log.appendPlainText(dado)
            QMessageBox.critical(self, "Não deu certo", dado)
        elif tipo == "fim":
            self.modo = None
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
        for p in self.passos:
            if p.get("sensivel") and p["valor"] is None:
                valor, ok = QInputDialog.getText(self, "Senha", f'Senha para o campo "{p["alvo"]["nome"]}":',
                                                 QLineEdit.EchoMode.Password)
                if not ok:
                    return
                p["valor"] = valor
        self.iniciar("repetir")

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
        PASTA.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(PASTA)))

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
