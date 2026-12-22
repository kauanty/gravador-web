"""Controle do navegador: gravar, repetir e executar rotinas."""
from .execucao import concluida, executar_linhas, repetir
from .gravacao import gravar
from .sessao import Sessao

__all__ = ["Sessao", "concluida", "executar_linhas", "gravar", "repetir"]
