"""Tela que liga cada campo preenchido na gravação a uma coluna do Excel."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QLabel, QMessageBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from .. import planilha as xl
from ..erros import ErroRotina
from . import tema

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
            tema.colorir(aviso, "erro")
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
