import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # repo root, wherever tests are run from

from mohalla_run.config import get_settings  # noqa: E402
from mohalla_run.store import Store

PKT = timezone(timedelta(hours=5))
DEMO_NOW = datetime(2026, 12, 12, 10, 0, tzinfo=PKT)   # judging morning, 10:00 PKT
ACCEPTANCE_TEXT = "2 kilo atta aur 1 litre doodh, Gali 4, shaam 6 baje, kal pay karunga."


class TempStore:
    def __init__(self, now=DEMO_NOW, **overrides):
        self.dir = Path(tempfile.mkdtemp(prefix="mohalla-test-"))
        self.now = now
        settings = get_settings(db_path=self.dir / "test.db", manifest_local_dir=self.dir / "manifests",
                                parser_mode="deterministic", **overrides)
        self.store = Store(settings, clock=lambda: self.now)

    def close(self):
        self.store.close()
        shutil.rmtree(self.dir, ignore_errors=True)
