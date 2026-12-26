# PyInstaller configuration. Build with scripts\build.ps1
from pathlib import Path

from swagger_ui_bundle import swagger_ui_path

root = Path(SPECPATH).parent
swagger_target = Path("swagger_ui_bundle") / "vendor" / swagger_ui_path.name
swagger_files = ("swagger-ui-bundle.js", "swagger-ui.css")

analysis = Analysis(
    [str(root / "packaging" / "launch.py")],
    pathex=[str(root)],
    datas=[(str(root / "frontend"), "frontend")]
    + [(str(swagger_ui_path / name), str(swagger_target)) for name in swagger_files],
    # uvicorn chooses these at run time.
    hiddenimports=[
        "uvicorn.lifespan.off",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.protocols.websockets.websockets_sansio_impl",
    ],
    excludes=["tkinter", "pytest", "PyInstaller", "setuptools", "pip"],
)
executable = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name="Hearth",
    icon=str(root / "packaging" / "icon.ico"),
    console=False,
    upx=False,
)
COLLECT(executable, analysis.binaries, analysis.datas, name="Hearth", upx=False)
