"""HTTP calls from Launcher, Workers and command-line tools."""
import json
from urllib.request import Request, urlopen

from ..config import setting
from ..data import repository as repo


def request(url, path, body=None):
    req = Request(url.rstrip("/") + "/" + path,
                  data=repo.encode(body).encode() if body is not None else None,
                  headers={"Authorization":"Bearer "+setting("TOKEN",""),"Content-Type":"application/json"})
    with urlopen(req,timeout=30) as response:
        return json.load(response)
