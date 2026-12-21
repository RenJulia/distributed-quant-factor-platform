import argparse
import json
from pathlib import Path
import threading
import socket

from .config import master_url, setting
from .data import repository
from .common.logs import configure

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
    s = commands.add_parser("brazil")
    s.add_argument("dataset")
    s.add_argument("--directory", type=Path, default=Path("data"))
    s.add_argument("--manifest")
    s = commands.add_parser("launcher")
    s.add_argument("--master",default=master_url())
    s.add_argument("--host", default=setting("CLIENT_HOST"))
    s = commands.add_parser("serve")
    s.add_argument("--host",default="127.0.0.1")
    s.add_argument("--port",type=int,default=8767)
    s.add_argument("--no-local-workers",action="store_true")
    s.add_argument("--task-timeout", "--lease", dest="lease", type=bounded(2,3600), default=300,
                   help="每个任务单次尝试的最长秒数，默认 300")
    s = commands.add_parser("worker")
    s.add_argument("--research-host",required=True)
    s.add_argument("--slot",type=int,default=0,help=argparse.SUPPRESS)
    s.add_argument("--master",default=master_url())
    s = commands.add_parser("show")
    s.add_argument("run")
    a = p.parse_args()
    if a.cmd=="init":
        repository.init()
    elif a.cmd=="brazil":
        from .data import brazil
        if repository.market_source(a.dataset):
            raise ValueError("数据集已存在，请使用新版本编号")
        source = a.manifest or brazil.prepare_archive(a.directory)
        symbols, rows = brazil.register(a.dataset, source)
        print(a.dataset, source, symbols, "个标的", rows, "条行情")
    elif a.cmd=="launcher":
        configure("launcher", a.host or socket.gethostname())
        from .client.launcher import launch
        try:
            launch(a.master,threading.Event(),a.host)
        except KeyboardInterrupt:
            pass
    elif a.cmd=="serve":
        import uvicorn
        from .master.http_server import create_app

        log = configure("master")
        config = uvicorn.Config(create_app(a.lease), host=a.host, port=a.port, log_config=None,
                                access_log=False, proxy_headers=False)
        # Bind once so the embedded Launcher also works with --port 0.
        with config.bind_socket() as listener:
            listener.listen(config.backlog)
            port = listener.getsockname()[1]
            log.info("服务启动 address=%s port=%s lease=%ss", a.host, port, a.lease)
            print(f"Master 服务 http://{a.host}:{port}", flush=True)
            if not a.no_local_workers:
                configure("launcher", socket.gethostname())
                from .client.launcher import start
                host = "127.0.0.1" if a.host == "0.0.0.0" else a.host
                stop, thread = start(f"http://{host}:{port}")
            try:
                uvicorn.Server(config).run(sockets=[listener])
            except KeyboardInterrupt:
                pass
            finally:
                if not a.no_local_workers:
                    stop.set()
                    thread.join()
    elif a.cmd=="worker":
        configure(f"worker-{a.slot}", a.research_host)
        from .client.worker import work
        work(a.master,a.research_host,a.slot)
    elif a.cmd=="show":
        from .master.research import detail
        result = detail(a.run)
        if result is None:
            p.error("未知批次")
        print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
