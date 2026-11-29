# -*- mode: python ; coding: utf-8 -*-
a = Analysis(["icpc.py"], pathex=[], binaries=[], datas=[], hiddenimports=[])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [],
          name="ICPC-Local", console=False, icon=None)
