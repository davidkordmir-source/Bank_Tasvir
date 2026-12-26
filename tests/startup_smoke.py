"""Check the actual splash, stage handoff and reduced-motion path offline."""
import os
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication
from bank import startup

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, patch.object(socket.socket,"connect",side_effect=AssertionError("network")):
        base = Path(tmp)
        settings = QSettings(str(base/"workspace.ini"),QSettings.IniFormat)
        settings.setValue("reducedMotion",True)
        settings.sync()
        assert startup.reduced(base)
        steps = []
        stage = startup.Splash.stage
        def track(splash,index,label):
            stage(splash,index,label)
            steps.append(index)
            if index==1 and "--capture" in sys.argv:
                splash.grab().save("/tmp/b14-splash.png")
            if index==3:
                def finish():
                    app = QApplication.instance()
                    assert app.workspace.isVisible() and not splash.isVisible()
                    assert not hasattr(app.workspace,"transition")
                    assert not app.windowIcon().isNull()
                    assert app.workspace.map.reduced_motion
                    app.workspace.close()
                    steps.append(4)
                    app.quit()
                QTimer.singleShot(600,finish)
        with patch.object(startup.Splash,"stage",track):
            assert startup.run(base)==0
        assert steps==[0,1,2,3,4],steps
        print("PASS Qt splash, four stages, reduced motion, window icon, actual workspace and shutdown")
