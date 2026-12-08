"""Generate git-ignored local credentials on a fresh checkout."""
from pathlib import Path
import os
import secrets

from .config import ROOT


def main():
    path = ROOT / ".env"
    try:
        fd = os.open(path,os.O_CREAT | os.O_EXCL | os.O_WRONLY,0o600)
    except FileExistsError:
        print("已有 .env，沿用现有配置")
        return
    with os.fdopen(fd,"w") as f:
        for key in ("QUANT_TOKEN","QUANT_DB_PASSWORD"):
            print(f"{key}={secrets.token_hex(24)}",file=f)
    print("配置已保存到 .env")

if __name__=="__main__":
    main()
