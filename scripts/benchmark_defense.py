"""From repo root: python -m scripts.benchmark_defense data/shared/catalog/2dcf*.json"""
from pathlib import Path
import json
from hashlib import sha256
from statistics import median
import sys
import shutil
from tempfile import TemporaryDirectory
from scripts.benchmark_rotation import isolated_db, master, measure, setup

independent = ["activity", "downside", "up_days"]
basic = ["momentum", "low_risk", "reversal", "multi_factor", "qlib_topk"]
alpha, regime = "alpha_rotation", "regime_rotation"
groups = dict(A=independent, B1=[alpha], B2=[regime], C1=independent+basic,
              C2=[alpha, "qlib_topk", regime])
sources = {p.stem:p.read_text() for p in Path("examples").glob("*/*.py")}
alpha_only = "--alpha-only" in sys.argv[2:]
output = Path("data/defense-alpha158.json" if alpha_only else "data/defense-results.json")


def run(tmp, path):
    version, manifest, parts = setup(path)
    info = dict(version=version, rows=sum(p["rows"] for p in parts), groups=groups,
                hashes={k:sha256(s.encode()).hexdigest() for k,s in sources.items()}, trials=[])
    trials = info["trials"]
    references = {}
    def trial(key, count, repeat, names, expanded=False):
        body = dict(dataset="benchmark",strategies=[dict(source=sources[name],
                    params={"expanded":1} if expanded else {}) for name in names])
        row = measure(url,body,count)
        if len(row["assignments"]) != count:
            raise RuntimeError(row["assignments"])
        folder = tmp/"results"/row["run"]
        size = sum(f.stat().st_size for f in folder.rglob("*.parquet"))
        row.update(case=key,repeat=repeat,bytes=size,names=names)
        for i,name in enumerate(names,1):
            result = row["results"][f"s{i}/report"]
            if references.setdefault(name,result) != result:
                raise RuntimeError((name, result, references[name]))
        trials.append(row)
        output.with_suffix(".tmp").write_text(json.dumps(info,ensure_ascii=False,indent=2))
        output.with_suffix(".tmp").replace(output)
        print(len(trials),key,count,repeat,row["seconds"],row["tasks"],len(row["assignments"]),flush=True)
        if folder.is_dir():
            shutil.rmtree(folder)
    with master() as url:
        for r in range(1,6):
            order = ["B1", "C2"] if alpha_only else list(groups)
            for key in order[r-1:]+order[:r-1]:
                for n in ((1,4) if r%2 else (4,1)):
                    trial(key,n,r,groups[key])
            # One measurement per unique strategy; both serial scenarios reuse matching timings.
            for name in ([] if alpha_only else independent+basic):
                trial(name,1,r,[name])
        def speed(k):
            def med(n):
                return median(t["seconds"] for t in trials if t["case"]==k and t["workers"]==n)
            return med(1)/med(4)
        best = "B1" if alpha_only else max(groups,key=speed)
        info["scaling"] = best
        for r in range(1,6):
            for n in ((2,3,6,8) if r%2 else (8,6,3,2)):
                trial(best,n,r,groups[best])
        for r in range(1,6):
            for n in ((1,4) if r%2 else (4,1)):
                trial("expanded",n,r,[alpha],True)


if __name__ == "__main__":
    with TemporaryDirectory(dir="data") as directory, isolated_db(Path(directory).resolve()):
        run(Path(directory).resolve(),Path(sys.argv[1]))
