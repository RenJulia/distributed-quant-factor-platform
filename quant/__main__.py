import argparse
import json

from . import data, repository
from .network import server
from .worker import work

# 确定每份数据放入多少股票
def bounded(low,high):
    def parse(s):
        n = int(s)
        if not low <= n <= high:
            raise argparse.ArgumentTypeError(f"范围为 {low} 至 {high}")
        return n
    return parse


def main():
    # 用法：python -m quant <命令>
    # init    连接 MySQL，创建存放数据、任务和结果所需的表。
    # seed    生成模拟数据，检查后写入 MySQL，供后续计算使用。
    # import  从外部文件读取数据，检查后写入 MySQL，供后续计算使用。
    # run     选定一份数据，把本次要做的任务和先后顺序写入数据库，打印批次 ID。
    # serve   启动 Master 的 HTTP 服务，接收 Worker 的请求和工作台的查询。
    # worker  启动一个计算进程，按批次 ID 向 Master 领取任务、执行计算并提交结果。
    # show    按批次 ID 从数据库读取并显示任务进度和最终结果。
    p = argparse.ArgumentParser(description="分布式因子选股平台")
    commands = p.add_subparsers(dest="cmd",required=True)
    commands.add_parser("init")
    for cmd in ("seed","import"):
        s = commands.add_parser(cmd)
        s.add_argument("dataset")
        s.add_argument("--chunk",type=bounded(1,512),default=16)
        if cmd=="seed":
            s.add_argument("--stocks",type=bounded(1,1000000),default=256)
            s.add_argument("--days",type=bounded(3,252),default=126)
            s.add_argument("--seed",type=int,default=42)
        else:
            s.add_argument("file")
            s.add_argument("--asof",required=True)
    s = commands.add_parser("run")
    s.add_argument("dataset")
    s.add_argument("--top",type=bounded(1,100),default=10)
    s = commands.add_parser("serve")
    s.add_argument("--host",default="127.0.0.1")
    s.add_argument("--port",type=int,default=8765)
    s.add_argument("--lease",type=bounded(2,3600),default=30)
    s.add_argument("--inline-bytes",type=bounded(0,16777216),default=65536)
    s = commands.add_parser("worker")
    s.add_argument("run")
    s.add_argument("--master",default="http://127.0.0.1:8765")
    s.add_argument("--name")
    s = commands.add_parser("show")
    s.add_argument("run")
    a = p.parse_args()
    if a.cmd=="init":
        repository.init()
    elif a.cmd=="seed":
        repository.ingest(a.dataset,"2025-06-30",f"模拟股票 seed={a.seed}",
                          data.demo(a.stocks,a.days,a.seed),a.chunk)
    elif a.cmd=="import":
        repository.ingest(a.dataset,a.asof,"用户股票快照",data.records(a.file),a.chunk)
    elif a.cmd=="run":
        print(repository.create(a.dataset,a.top))
    elif a.cmd=="serve":
        with server(a.host,a.port,a.lease,a.inline_bytes) as http:
            print(f"Master 服务 http://{a.host}:{a.port}",flush=True)
            http.serve_forever()
    elif a.cmd=="worker":
        if work(a.master,a.run,a.name)!="done":
            raise SystemExit("批次失败，使用 show 查看失败任务")
    elif a.cmd=="show":
        print(json.dumps(repository.inspect(a.run),ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
