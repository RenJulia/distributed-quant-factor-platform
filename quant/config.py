import os
from pathlib import Path

# Only load this project's simple KEY=value file. Environment always wins.
ROOT = Path(__file__).resolve().parent.parent
if (ROOT / ".env").is_file():
    for line in (ROOT / ".env").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k, v)

def setting(key, default=None):
    return os.environ.get("QUANT_" + key, default)
