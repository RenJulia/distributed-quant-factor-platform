"""Optional read-only teaching example. This process does not claim or submit work."""
import hmac
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from quant.config import setting
from quant.master import research
from quant.web.presentation import run_view

app = FastAPI(title="策略平台 · 查询批次示例")
bearer = HTTPBearer()


class BatchQuery(BaseModel):
    run: str


@app.post("/research/detail")
def detail(query: BatchQuery, auth: HTTPAuthorizationCredentials = Depends(bearer)):
    secret = setting("TOKEN")
    if not secret or not hmac.compare_digest(auth.credentials.encode(), secret.encode()):
        raise HTTPException(401, "令牌无效")
    batch = research.detail(query.run)
    if batch is None:
        raise HTTPException(404, "未知批次")
    return run_view(batch)
