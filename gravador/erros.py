"""Erros com mensagens prontas para mostrar ao usuário."""


class ErroRotina(Exception):
    """Erro com mensagem pronta para mostrar ao usuário."""


class ErroSite(ErroRotina):
    """O site não abriu."""


class ErroFatal(ErroRotina):
    """Não adianta continuar com as próximas linhas (login recusado, navegador fechado)."""


class ErroPasso(ErroRotina):
    def __init__(self, resumo, pacote):
        super().__init__(resumo + (f"\n\nDiagnóstico salvo em:\n{pacote}" if pacote else ""))
        self.resumo = " ".join(resumo.split())


class Cancelado(Exception):
    pass
