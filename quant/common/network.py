import hmac
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

from ..data import repository as repo
from ..config import ROOT, setting

WEB = ROOT / "quant" / "web"


class Handler(BaseHTTPRequestHandler):
    def reply(self, value, status=200, mime="application/json"):
        data = value if isinstance(value,bytes) else repo.encode(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        if hmac.compare_digest(self.headers.get("Authorization","").encode(),
                               ("Bearer "+self.server.secret).encode()):
            return True
        self.reply({"error":"令牌无效"},401)
        return False

    # master处理浏览器工作台读取请求,(页面和脚本下载、数据集列表、批次列表、进度和结果查询)
    def do_GET(self):
        if self.path=="/":
            from ..web.presentation import index_page
            return self.reply(index_page(), mime="text/html")
        if self.path in ("/cytoscape.js", "/research.js"):
            file, mime = {
                "/cytoscape.js": (WEB / "vendor/cytoscape.min.js", "text/javascript"),
                "/research.js": (WEB / "research.js", "text/javascript"),
            }[self.path]
            return self.reply(file.read_bytes(), mime=mime)
        if not self.authorized():
            return
        try:
            if self.path in ("/stock-examples", "/independent-examples"):
                group = "subtasks" if self.path == "/stock-examples" else "independent"
                root = ROOT / "examples" / group
                self.reply([[p.name, p.read_text()] for p in sorted(root.glob("*.py"))])
            elif self.path=="/datasets":
                from ..data.market import dictionary
                self.reply([dict(id=row["id"], stocks=row["stocks"], asof=row["asof"],
                                 fields=dictionary(row["source"])) for row in repo.datasets()])
            elif self.path=="/runs":
                self.reply([{k: row[k] for k in ("id", "dataset", "stocks", "asof_date", "created")}
                            for row in repo.runs()])
            elif self.path.startswith("/runs/"):
                from ..master import research
                run = self.path[6:]
                detail = research.detail(run)
                if detail is None:
                    raise KeyError(run)
                from ..web.presentation import run_view
                self.reply(run_view(detail))
            else:
                self.reply({"error":"unknown path"},404)
        except KeyError:
            self.reply({"error":"未知批次"},404)
        except Exception:
            logging.exception("GET failed")
            self.reply({"error":"暂时无法读取数据，请稍后重试"},500)

    # master将提交策略、机器登记、任务领取、续租、错误上报交给对应的后端函数。
    def do_POST(self):
        if not self.authorized():
            return
        try:
            n = int(self.headers.get("Content-Length",0))
            if not 0 < n <= 32*1024*1024:
                return self.reply({"error":"请求大小超限"},413)
            body = json.loads(self.rfile.read(n))
            lease = self.server.lease
            # 	Launcher	上报本机可用资源，询问任务需求
            if self.path=="/research/hosts":
                from ..master import research
                research.register(body["host"],body["slots"],body["memory"])
                self.reply(research.demand(body.get("available")))
            #Worker	申请领取任务
            elif self.path=="/research/claim":
                from ..master import research
                self.reply(research.claim(body["host"],body["worker"],body["slot"],body["memory"],lease))
            elif self.path == "/research/preview":
                from ..master import research
                from ..web.presentation import run_view
                self.reply(run_view(research.preview(body["dataset"], body["strategies"])))
            # 策略研究员前端后端衔接
            elif self.path=="/runs":
                from ..master import research
                self.reply({"run":research.submit(body["dataset"],body["strategies"])},201)
            elif self.path in ("/beat","/error"):
                ok = repo.update(body["run"],body["name"],body["token"],self.path[1:],lease,
                                 body.get("error",""))
                self.reply({"ok":ok},200 if ok else 409)
            else:
                self.reply({"error":"unknown path"},404)
        except (KeyError, ValueError, TypeError, SyntaxError) as e:
            if self.path in ("/research/preview", "/runs"):
                from ..web.presentation import strategy_error
                self.reply({"error": strategy_error(e)}, 400)
            else:
                self.reply({"error":str(e)},400)
        except Exception:
            logging.exception("POST failed")
            self.reply({"error":"暂时无法处理请求，请稍后重试"},500)

    def log_message(self, *args):
        pass

# 创建并配置 Master 的 HTTP 服务器,返回配置好的服务器
def server(host,port,lease):
    secret = setting("TOKEN")
    if not secret:
        raise ValueError("请设置 QUANT_TOKEN")
    http = ThreadingHTTPServer((host,port),Handler)
    http.secret, http.lease = secret, lease
    return http

# 启动器、worker的http服务
def request(url, path, body=None):
    req = Request(url.rstrip("/") + "/" + path,
                  data=repo.encode(body).encode() if body is not None else None,
                  headers={"Authorization":"Bearer "+setting("TOKEN",""),"Content-Type":"application/json"})
    with urlopen(req,timeout=30) as response:
        return json.load(response)
