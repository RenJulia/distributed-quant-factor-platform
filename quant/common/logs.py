"""Local service logs. Each slot writes its own file, including after a restart."""
from datetime import date, timedelta
import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from urllib.parse import quote

from ..config import ROOT, setting


class DailyLog(TimedRotatingFileHandler):
    """Expire by calendar date even when the service skipped several days."""

    def __init__(self, path, days):
        super().__init__(path, when="midnight", backupCount=days, encoding="utf-8", delay=True)
        self.prune()

    def prune(self):
        path = Path(self.baseFilename)
        cutoff = date.today() - timedelta(days=self.backupCount)
        for archive in path.parent.glob(path.name + ".????-??-??"):
            try:
                day = date.fromisoformat(archive.name[-10:])
            except ValueError:
                continue
            if day < cutoff:
                archive.unlink(missing_ok=True)

    def doRollover(self):
        super().doRollover()
        self.prune()


def configure(role, host=None):
    directory = Path(setting("LOG_DIR", ROOT / "logs"))
    if host:
        directory /= "host-" + quote(host, safe="")
    days = int(setting("LOG_DAYS", 14))
    if not 1 <= days <= 3650:
        raise ValueError("QUANT_LOG_DAYS 须在 1 到 3650 之间")
    directory.mkdir(parents=True, exist_ok=True)
    handler = DailyLog(directory / f"{role}.log", days)
    handler.setFormatter(logging.Formatter(
        f"%(asctime)s | %(levelname)s | {role} | pid=%(process)d | %(message)s"))
    # The embedded Launcher shares the Master's process but has its own logger.
    logger = logging.getLogger("quant.client.launcher" if role == "launcher" else None)
    for old in list(logger.handlers):
        if isinstance(old, DailyLog):
            logger.removeHandler(old)
            old.close()
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    if role == "launcher":
        logger.propagate = False
    return logger
