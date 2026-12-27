"""Exercise the real Qt board action and results on documented synthetic inputs."""
import tempfile
from pathlib import Path
from PySide6.QtCore import QTimer
from desktop_smoke import QApplication, style, Window, wait
from test_landscape import fixture
from bank import catalog,studio
from bank.native_landscape import Landscape

app = QApplication([])
style(app)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    images = root/"scenes"
    images.mkdir()
    for year in (2019,2022):
        fixture(images/f"Landscape {year}.tif",year)
    window = Window(root)
    try:
        window.show()
        window.scanner.start(images)
        wait(lambda: window.scanner.snapshot()["phase"]=="done")
        with catalog.connection(window.db) as db:
            for item in catalog.results(db,{})["items"]:
                studio.modify(db,window.scanner,dict(action="pin",id=item["id"]))
        window.open_studio()
        desk = window.studio
        desk.switch(desk.BOARD)
        wait(lambda: len(desk.state.get("board",[]))==2)
        events = []
        def test_dialog():
            dlg = app.activeModalWidget()
            try:
                assert isinstance(dlg,Landscape)
                dlg.second.setCurrentIndex(2)
                dlg.run_button.click()
                wait(lambda: dlg.run_button.isEnabled())
                events.append(dlg.output.toPlainText())
                dlg.grab().save("/tmp/b15-landscape.png")
            finally:
                dlg.reject()
        QTimer.singleShot(0,test_dialog)
        desk.board.landscape.click()
        assert events and "25.0" in events[0] and "2022-07-15" in events[0],events
        print("PASS Qt board to paired seasonal analysis")
    finally:
        window.close()
