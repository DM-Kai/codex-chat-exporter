"""Build the Windows x64 single-file application using the active Python environment."""
from pathlib import Path
import os
import sys
import subprocess
from io import BytesIO
from PIL import Image
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QBuffer, QIODevice

base = Path(__file__).resolve().parent
sys.path.insert(0,str(base/'app'))
from style import icon

def main():
    os.chdir(base)
    build=base/'build'
    build.mkdir(exist_ok=True)
    app=QApplication([])
    data=QBuffer()
    data.open(QIODevice.WriteOnly)
    assert icon('brand').pixmap(256,256).save(data,'PNG')
    image=Image.open(BytesIO(bytes(data.data())))
    image.save(build/'CodexExporter.ico',sizes=[(n,n) for n in (16,24,32,48,64,128,256)])
    args=[sys.executable,'-m','PyInstaller','--clean','--noconfirm','--onefile','--windowed',
          '--name','CodexExporter','--icon',str(build/'CodexExporter.ico'),
          '--distpath',str(base/'dist'),'--specpath',str(build),'--workpath',str(build/'cache'),
          '--paths',str(base/'app'),'--hidden-import','zstandard.backend_c',
          '--exclude-module','tkinter','--exclude-module','numpy','--exclude-module','matplotlib',
          '--exclude-module','IPython','--exclude-module','pytest','--exclude-module','PyQt5',
          '--exclude-module','PyQt6','--exclude-module','PySide2','--exclude-module','scipy',
          '--exclude-module','pandas','--exclude-module','torch','--noupx',str(base/'app'/'main.py')]
    subprocess.run(args,check=True)
if __name__=='__main__':
    main()

