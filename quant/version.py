"""Pin each run to the strategy and logical task contract deployed at startup."""
from hashlib import sha256
from pathlib import Path

# 为策略、dag、pool生成版本的身份标识
def fingerprint():
    base = Path(__file__).parent
    digest = sha256()
    for name in ("strategy.py","dag.py","pool.py"):
        digest.update((base/name).read_bytes())
    return digest.hexdigest()


VERSION = fingerprint()
