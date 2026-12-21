"""HTTP calls from Launcher, Workers and command-line tools."""
import json
from urllib.request import Request, urlopen

from ..config import setting


def request(url, path, body=None):
    data = None if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    req = Request(url.rstrip("/") + "/" + path,
                  data=data,
                  headers={"Authorization":"Bearer "+setting("TOKEN",""),"Content-Type":"application/json"})
    with urlopen(req,timeout=30) as response:
        return json.load(response)
