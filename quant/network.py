import hmac
import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

from . import repository as repo
from .config import setting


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

    # master处理浏览器工作台读取请求
    def do_GET(self):
        if self.path=="/":
            return self.reply(Path(__file__).with_name("index.html").read_bytes(),mime="text/html")
        if self.path in ("/cytoscape.js", "/research.js", "/dual-ma.py"):
            root = Path(__file__).parent
            file, mime = {
                "/cytoscape.js": (root / "vendor/cytoscape.min.js", "text/javascript"),
                "/research.js": (root / "research.js", "text/javascript"),
                "/dual-ma.py": (root.parent / "examples/dual_ma.py", "text/plain"),
            }[self.path]
            return self.reply(file.read_bytes(), mime=mime)
        if not self.authorized():
            return
        try:
            if self.path=="/datasets":
                self.reply(repo.datasets())
            elif self.path=="/runs":
                self.reply(repo.runs())
            elif self.path.startswith("/runs/"):
                from . import research
                run = self.path[6:]
                detail = research.detail(run)
                if detail is None:
                    raise KeyError(run)
                self.reply(detail)
            else:
                self.reply({"error":"unknown path"},404)
        except KeyError:
            self.reply({"error":"未知批次"},404)
        except Exception:
            logging.exception("GET failed")
            self.reply({"error":"数据访问失败"},500)

    # master处理worker请求
    def do_POST(self):
        if not self.authorized():
            return
        try:
            n = int(self.headers.get("Content-Length",0))
            if not 0 < n <= 32*1024*1024:
                return self.reply({"error":"请求大小超限"},413)
            body = json.loads(self.rfile.read(n))
            lease = self.server.lease
            if self.path=="/research/hosts":
                from . import research
                research.register(body["host"],body["slots"],body["memory"])
                self.reply(research.demand(body.get("available")))
            elif self.path=="/research/claim":
                from . import research
                self.reply(research.claim(body["host"],body["worker"],body["slot"],body["memory"],lease))
            elif self.path=="/runs":
                from . import research
                self.reply({"run":research.submit(body["dataset"],body["strategies"])},201)
            elif self.path in ("/beat","/error"):
                ok = repo.update(body["run"],body["name"],body["token"],self.path[1:],lease,
                                 body.get("error",""))
                self.reply({"ok":ok},200 if ok else 409)
            else:
                self.reply({"error":"unknown path"},404)
        except (KeyError, ValueError, TypeError, SyntaxError) as e:
            self.reply({"error":str(e)},400)
        except Exception:
            logging.exception("POST failed")
            self.reply({"error":"调度服务异常"},500)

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

# worker的http服务
def request(url, path, body=None):
    req = Request(url.rstrip("/") + "/" + path,
                  data=repo.encode(body).encode() if body is not None else None,
                  headers={"Authorization":"Bearer "+setting("TOKEN",""),"Content-Type":"application/json"})
    with urlopen(req,timeout=30) as response:
        return json.load(response)
