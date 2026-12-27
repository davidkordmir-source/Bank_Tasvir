"""Run on the synthetic db from tests/million_regions.py --keep DIRECTORY."""
from pathlib import Path
import sys
from types import SimpleNamespace

from PySide6.QtWidgets import QWidget
from desktop_smoke import QApplication, wait
from bank.native_grid import ContactSheet
from bank.native_theme import THEMES

app = QApplication([])
profile = Path(sys.argv[1]).absolute()/"million.sqlite"
assert profile.is_file()
host = QWidget()
host.host = SimpleNamespace(db=profile)
host.theme = THEMES["graphite"]
host.resize(1200,780)
grid = ContactSheet(host)
grid.resize(host.size())
# The benchmark contains synthetic catalog rows, no actual images.
grid.offline = {1}
try:
    host.show()
    grid.apply({"sort":"newest"})
    wait(lambda: grid.count==1_000_000)
    assert grid.item(0)["id"]==1_000_000
    grid.timeline(True)
    grid.apply({"sort":"timeline"})
    wait(lambda: grid.count==1_000_000 and grid.item(0) is not None)
    assert grid.item(0)["id"]==1
    grid.choose(999999)
    wait(lambda: grid.item(999999) is not None)
    assert grid.item(999999)["id"]==1_000_000
    assert len(grid.pages)<=grid.MAX_PAGES and len(grid.thumbs)<=grid.MAX_THUMBS
    print("PASS Qt first and last of 1,000,000",len(grid.pages),"pages", len(grid.thumbs),"thumbnail slots")
finally:
    grid.shutdown()
    host.close()
