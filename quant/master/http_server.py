"""FastAPI routes for the research workspace and the distributed executors."""
from contextlib import asynccontextmanager
import threading
import hmac
import logging

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StrictInt
from starlette.exceptions import HTTPException as HTTPError

from ..config import ROOT, setting
from ..data import repository as repo
from ..data.market import dictionary
from . import research
from ..web.presentation import index_page, run_view, strategy_error

__all__ = ["create_app"]

WEB = ROOT / "quant" / "web"
MAX_BODY = 32 * 1024 * 1024


class Selection(BaseModel):
    source: str
    params: dict = Field(default_factory=dict)


class Batch(BaseModel):
    dataset: str
    strategies: list[Selection] = Field(min_length=1, max_length=8)


class Resume(BaseModel):
    run: str
    replacements: dict[str, str] = Field(default_factory=dict)


class Claim(BaseModel):
    host: str
    worker: str
    slots: StrictInt
    slot: StrictInt
    memory: StrictInt


class Sample(BaseModel):
    slot: StrictInt = Field(ge=0, lt=128)
    pid: StrictInt = Field(gt=0, le=2**32)
    cpu: float = Field(ge=0, le=1000000, allow_inf_nan=False)
    rss: StrictInt = Field(ge=0, lt=2**63)


class Samples(BaseModel):
    host: str = Field(min_length=1, max_length=96, pattern=r"^[^/]+$")
    samples: list[Sample] = Field(min_length=1, max_length=128)


class Lease(BaseModel):
    run: str
    name: str
    token: str


class Failure(Lease):
    error: str = ""
    category: str = ""


def create_app(lease: int = 300) -> FastAPI:
    secret = setting("TOKEN")
    if not secret:
        raise ValueError("请设置 QUANT_TOKEN")

    @asynccontextmanager
    async def lifespan(app):
        try:
            repo.init_monitoring()
        except Exception:
            logging.exception("资源监控表初始化失败，计算服务继续启动")
        stop = threading.Event()

        def maintain():
            # 即使所有客户端都退出，也能回收超时任务并结算批次。
            while not stop.is_set():
                try:
                    app.state.demand = research.demand()
                except Exception:
                    logging.exception("检查任务状态失败")
                stop.wait(1)

        thread = threading.Thread(target=maintain, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=2)

    app = FastAPI(lifespan=lifespan, title="策略计算平台", redoc_url=None, redirect_slashes=False)

    app.state.demand = {"demand": 0, "ready": 0}

    async def authorize(auth: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False))):
        if not auth or not hmac.compare_digest(auth.credentials.encode(), secret.encode()):
            raise HTTPException(401, "令牌无效")

    api = APIRouter(dependencies=[Depends(authorize)], responses={
        401: {"description": "令牌无效"},
        "4XX": {"description": "400 请求错误、404 未知批次或 413 请求大小超限",
                "content": {"application/json": {"example": {"error": "请检查请求字段和类型"}}}},
    })

    @app.middleware("http")
    async def limits(req, call_next):
        if req.method == "POST":
            length = req.headers.get("content-length", "")
            if not length.isdecimal() or len(length) > 12 or not 0 < int(length) <= MAX_BODY:
                return JSONResponse({"error": "请求大小超限"}, 413, headers={"Cache-Control": "no-store"})
        response = await call_next(req)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPError)
    async def http_error(req, exc):
        return JSONResponse({"error": exc.detail}, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(req, exc):
        # Do not echo request bodies, uploaded code, or lease tokens.
        message = "请检查请求字段和类型"
        if any(e["loc"] == ("body", "strategies") for e in exc.errors()):
            message = "每批须包含 1 至 8 个策略配置"
        return JSONResponse({"error": message}, 400)

    async def invalid_input(req, exc):
        if req.method == "GET":
            if isinstance(exc, KeyError):
                return JSONResponse({"error": "未知批次"}, 404)
            logging.exception("GET failed", exc_info=exc)
            return JSONResponse({"error": "暂时无法读取数据，请稍后重试"}, 500)
        message = strategy_error(exc) if req.url.path in ("/research/preview", "/research/resume", "/runs") else str(exc)
        return JSONResponse({"error": message}, 400)

    for error in (KeyError, ValueError, TypeError, SyntaxError):
        app.add_exception_handler(error, invalid_input)

    @app.exception_handler(Exception)
    async def internal_error(req, exc):
        message = "暂时无法读取数据" if req.method == "GET" else "暂时无法处理请求"
        return JSONResponse({"error": message + "，请稍后重试"}, 500, headers={"Cache-Control": "no-store"})

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def workspace():
        return HTMLResponse(index_page())

    @app.get("/research.js", include_in_schema=False)
    @app.get("/workspace.js", include_in_schema=False)
    @app.get("/monitor.js", include_in_schema=False)
    def workspace_script(request: Request):
        return FileResponse(WEB / request.url.path.rsplit("/", 1)[-1], media_type="text/javascript")

    @app.get("/workspace.css", include_in_schema=False)
    def workspace_styles():
        return FileResponse(WEB / "workspace.css", media_type="text/css")

    @app.get("/cytoscape.js", include_in_schema=False)
    def graph_script():
        return FileResponse(WEB / "vendor/cytoscape.min.js", media_type="text/javascript")

    def examples(group):
        return [[p.name, p.read_text()] for p in sorted((ROOT / "examples" / group).glob("*.py"))]

    @api.get("/stock-examples", summary="带子任务的示例策略")
    def stock_examples():
        return examples("subtasks")

    @api.get("/independent-examples", summary="独立示例策略")
    def independent_examples():
        return examples("independent")

    @api.get("/datasets", summary="行情与字段字典")
    def datasets():
        return [dict(id=r["id"], stocks=r["stocks"], asof=r["asof"], fields=dictionary(r["source"]))
                for r in repo.datasets()]

    @api.get("/runs", summary="历史批次")
    def runs():
        return [{k: r[k] for k in ("id", "dataset", "stocks", "asof_date", "created",
                                          "title", "titles", "strategy_count", "task_count",
                                          "state", "reused")} for r in repo.runs()]

    @api.get("/runs/{run}", summary="查询任务、依赖图与报告")
    def detail(run: str):
        batch = research.detail(run)
        if batch is None:
            raise HTTPException(404, "未知批次")
        return run_view(batch)

    @api.post("/research/samples", summary="上报本机 Worker 进程采样")
    def sample(body: Samples):
        repo.record_samples({f"{body.host}/{s.slot}-{s.pid}": (s.cpu, s.rss) for s in body.samples})
        return {"ok": True}

    @api.get("/runs/{run}/samples", summary="读取批次的 Worker 采样历史")
    def samples(run: str):
        return repo.worker_samples(run)

    @api.post("/research/preview", summary="校验策略并预览依赖图")
    def preview(body: Batch):
        return run_view(research.preview(body.dataset, [s.model_dump() for s in body.strategies]))

    @api.post("/runs", status_code=201, summary="提交策略，创建计算批次")
    def submit(body: Batch) -> dict[str, str]:
        return {"run": research.submit(body.dataset, [s.model_dump() for s in body.strategies])}

    @api.post("/research/resume", status_code=201, summary="修正策略并续算")
    def resume(body: Resume):
        return research.resume(body.run, body.replacements)

    @api.get("/research/demand", summary="查询就绪任务数量")
    def demand():
        return app.state.demand

    @api.post("/research/claim", summary="Worker 领取就绪任务")
    def claim(body: Claim):
        return research.claim(body.host, body.worker, body.slot, body.memory, lease, body.slots)

    conflict = {409: {"description": "租约已失效", "content": {"application/json": {"example": {"ok": False}}}}}

    @api.post("/error", summary="上报策略或数据库异常", responses=conflict)
    def report_error(body: Failure, response: Response) -> dict[str, bool]:
        action = "database_error" if body.category == "database" else "error"
        ok = repo.update(body.run, body.name, body.token, action, body.error)
        logging.warning("异常上报 run=%s task=%s category=%s accepted=%s", body.run, body.name, action, ok)
        if not ok:
            response.status_code = 409
        return {"ok": ok}

    app.include_router(api)
    return app
