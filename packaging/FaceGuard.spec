# CPU desktop collection. Third-party binaries come from the build interpreter.
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
ui = root / 'src/faceguard/ui'
files = [*ui.glob('*.qml'), *ui.glob('*.svg'), *ui.glob('shaders/*.qsb'),
         ui / 'assets/ink-lake-v2.png']
files.extend(p for p in (ui / 'assets/diting-motion-v6').rglob('*')
             if p.suffix in {'.qml', '.qad', '.png', '.mesh'})
a = Analysis(
    [str(root / 'run_app.py')], pathex=[str(root / 'src')],
    datas=[(str(p), str(Path('faceguard/ui') / p.parent.relative_to(ui))) for p in files]
          + collect_data_files('tzdata'),
    hiddenimports=['PySide6.QtQuick', 'PySide6.QtQuick3D', 'PySide6.QtMultimedia',
                   'PySide6.QtPdf', 'PySide6.QtSvg', 'PySide6.QtTest'],
    excludes=['tkinter', 'pandas', 'scipy', 'sklearn', 'pyarrow', 'matplotlib',
              'pytest', 'IPython', 'jupyter', 'tensorboard', 'onnx', 'onnxruntime'],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='FaceGuard',
          console=False, debug=False, strip=False, upx=False,
          icon=str(Path(DISTPATH).parent / 'FaceGuard.ico'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='FaceGuard')
