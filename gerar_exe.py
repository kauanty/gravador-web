"""Gera o executável: python gerar_exe.py  ->  dist/GravadorWeb-windows.zip"""
import shutil

import PyInstaller.__main__

NOME = "GravadorWeb"
PyInstaller.__main__.run([
    "--noconfirm", "--clean", "--windowed", "--name", NOME, "--collect-all", "playwright", "app.py",
])
print("Pronto:", shutil.make_archive(f"dist/{NOME}-windows", "zip", "dist", NOME))
