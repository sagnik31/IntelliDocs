# PyInstaller spec for the AI service in the Windows desktop build: a onedir
# bundle, intellidocs-ai.exe with its libraries beside it, and prompt/,
# schemas/ and routing/ (the router's labelled examples) at the top of the
# folder, where INTELLIDOCS_RESOURCE_DIR points.
# Built by build.ps1 with Python 3.10 and the pinned scripts/requirements.txt
# and build-requirements.txt; see docs/desktop.md.
import os
import pkgutil

from PyInstaller.utils.hooks import collect_all, collect_submodules

HERE = os.path.dirname(os.path.abspath(SPEC))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "..", "scripts"))
SRC = os.path.join(SCRIPTS, "src")

# The service's own packages and modules, all of them: some are reached by
# name at run time (the pipeline's nodes, the providers).
own = []
for mod in pkgutil.iter_modules([SRC]):
    if mod.name in ("tests",):
        continue
    own.append(mod.name)
    if mod.ispkg:
        own += collect_submodules(mod.name)

hidden = own + collect_submodules("uvicorn") + collect_submodules("langgraph")
datas = [(os.path.join(SCRIPTS, d), d) for d in ("prompt", "schemas", "routing")]
binaries = []
for pkg in ("psycopg", "psycopg_binary", "langgraph.checkpoint.postgres", "pymupdf", "fitz"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hidden += h

a = Analysis(
    [os.path.join(HERE, "intellidocs_ai.py")],
    pathex=[SRC],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "IPython", "matplotlib"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="intellidocs-ai",
    console=True,  # shares the launcher's hidden console, for Ctrl+Break
    upx=False,
    contents_directory=".",
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ai-service")
