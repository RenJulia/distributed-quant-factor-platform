import argparse
import json
from pathlib import Path
import threading

from . import repository
from .network import server

def bounded(low,high):
    def parse(s):
        n = int(s)
        if not low <= n <= high:
            raise argparse.ArgumentTypeError(f"范围为 {low} 至 {high}")
        return n
    return parse


def main():
    p = argparse.ArgumentParser(description="分布式策略研究平台")
    commands = p.add_subparsers(dest="cmd",required=True)
    commands.add_parser("init")
    s = commands.add_parser("import-market")
    s.add_argument("dataset")
    s.add_argument("file",type=Path)
    s = commands.add_parser("french49")
    s.add_argument("dataset")
    s.add_argument("--start",default="1980-01-01")
    s.add_argument("--end",default="2024-12-31")
    s.add_argument("--archive",type=Path)
    s = commands.add_parser("launcher")
    s.add_argument("--master",default="http://127.0.0.1:8765")
    s.add_argument("--host")
    s = commands.add_parser("serve")
    s.add_argument("--host",default="127.0.0.1")
    s.add_argument("--port",type=int,default=8765)
    s.add_argument("--no-local-workers",action="store_true")
    s.add_argument("--lease",type=bounded(2,3600),default=30)
    s = commands.add_parser("worker")
    s.add_argument("--research-host",required=True)
    s.add_argument("--slot",type=int,default=0,help=argparse.SUPPRESS)
    s.add_argument("--master",default="http://127.0.0.1:8765")
    s = commands.add_parser("show")
    s.add_argument("run")
    a = p.parse_args()
    if a.cmd=="init":
        repository.init()
    elif a.cmd in ("import-market","french49"):
        from . import market
        rows, instruments = (market.import_csv(a.dataset,a.file) if a.cmd=="import-market"
                             else market.import_french(a.dataset,a.start,a.end,a.archive))
        print(f"{rows} 行 · {instruments} 个标的")
    elif a.cmd=="launcher":
        from .launcher import launch
        try:
            launch(a.master,threading.Event(),a.host)
        except KeyboardInterrupt:
            pass
    elif a.cmd=="serve":
        with server(a.host,a.port,a.lease) as http:
            print(f"Master 服务 http://{a.host}:{a.port}",flush=True)
            if a.no_local_workers:
                http.serve_forever()
            else:
                from .launcher import start
                host = "127.0.0.1" if a.host=="0.0.0.0" else a.host
                stop, thread = start(f"http://{host}:{http.server_port}")
                try:
                    http.serve_forever()
                finally:
                    stop.set()
                    thread.join()
    elif a.cmd=="worker":
        from .research_worker import work
        work(a.master,a.research_host,a.slot)
    elif a.cmd=="show":
        from .research import detail
        result = detail(a.run)
        if result is None:
            p.error("未知批次")
        print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
