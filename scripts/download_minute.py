"""Download the fixed CSI 500 pool's public one-minute Parquet files. Resume by rerunning."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess

import polars as pl

from scripts.prepare_qlib import snapshot

ROOT = Path('data/minute/raw')
REPO = 'https://huggingface.co/datasets/neigezhu/china-a-share-1min-ohlcv'


def fetch(code):
    path = ROOT / f'{code}.parquet'
    if path.exists():
        return True
    tmp = path.with_suffix('.part')
    url = f'{REPO}/resolve/main/data/stock_1m/{code[:2]}/{code[2:]}.parquet'
    try:
        subprocess.run(['curl', '-fsSL', '--max-time', '120', '--retry', '2',
                        '--proto', '=https', '-o', str(tmp), url], check=True)
        schema = pl.read_parquet_schema(tmp)
        if not {'symbol', 'exchange', 'timestamp', 'open', 'high', 'low', 'close', 'volume', 'turnover'} <= schema.keys():
            raise ValueError('unexpected schema')
        tmp.replace(path)
        return True
    except (subprocess.CalledProcessError, pl.exceptions.PolarsError, ValueError) as exc:
        print(code, exc, flush=True)
        return False


if __name__ == '__main__':
    ROOT.mkdir(parents=True, exist_ok=True)
    _, symbols = snapshot(Path('data/qlib/000905.xls'), 500)
    with ThreadPoolExecutor(max_workers=10) as pool:
        ok = sum(pool.map(fetch, sorted(symbols)))
    print('Downloaded', ok, '/', len(symbols))
    if ok != len(symbols):
        raise SystemExit(1)
