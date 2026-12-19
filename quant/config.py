import os
from pathlib import Path

# Environment wins over the selected configuration file.
ROOT = Path(__file__).resolve().parent.parent
config_file = ROOT / os.environ.get("QUANT_ENV_FILE", ".env")
if config_file.is_file():
    for line in config_file.read_text(encoding="utf-8-sig").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            if "=" not in line:
                raise ValueError(f"{config_file.name} 中每项配置需要使用 KEY=value 格式")
            k, v = line.split("=", 1)
            os.environ.setdefault(k, v)

def setting(key, default=None):
    return os.environ.get("QUANT_" + key, default)


def master_url():
    return setting("MASTER_URL", "http://127.0.0.1:8767")
