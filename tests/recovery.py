"""MySQL + HTTP acceptance. Run with python -m tests.recovery."""
import json
import os
from unittest.mock import patch
import subprocess
import sys
import threading
import time
import uuid
from urllib.error import HTTPError
from quant import data, repository as repo
from quant.network import server, request
from quant.worker import execute,work
from quant.version import VERSION
from quant.strategy import exposure


def start(limit):
    http = server("127.0.0.1",0,2,limit)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    return http,f"http://127.0.0.1:{http.server_port}"


def stop(http):
    http.shutdown()
    http.server_close()


def main():
    dataset = "recovery-"+uuid.uuid4().hex[:10]
    repo.ingest(dataset,"2025-06-30","中断恢复测试",data.demo(12,8,9),4)
    run = repo.create(dataset,3)
    http,url = start(65536)
    try:
        first = request(url,"claim",dict(run=run,version=VERSION,worker="first"))
        assert "value" in first["inputs"][0]
        execute(url,first)
        # Kill the actual calculation after MySQL acknowledges two of four stocks.
        code = """
import json, os, sys, time
from quant import worker
from quant.network import request
from quant.version import VERSION
url, run = sys.argv[1:]
job = request(url, "claim", dict(run=run, version=VERSION, worker="lost"))
def pause_after_commit(url, path, body):
    reply = request(url, path, body)
    if path == "checkpoint":
        print(json.dumps(job), flush=True)
        time.sleep(60)
    return reply
worker.request = pause_after_commit
worker.execute(url, job)
"""
        child = subprocess.Popen([sys.executable,"-c",code,url,run],stdout=subprocess.PIPE,text=True,
                                 env=dict(os.environ, QUANT_CHECKPOINT_ROWS="2"))
        try:
            lost = json.loads(child.stdout.readline())
        finally:
            child.kill()
            child.wait()
            child.stdout.close()
    finally:
        stop(http)
    time.sleep(2.1)
    http,url = start(0)
    try:
        replacement = request(url,"claim",dict(run=run,version=VERSION,worker="replacement"))
        assert replacement["name"]==lost["name"] and "ref" in replacement["inputs"][0]
        try:
            request(url,"finish",dict(run=run,name=lost["name"],token=lost["token"],result=[],summary={}))
        except HTTPError as exc:
            assert exc.code==409
        else:
            raise AssertionError("旧租约提交成功")
        saved = replacement["checkpoints"]
        assert len(saved)==1 and saved[0]["end"]==2
        try:
            request(url,"checkpoint",dict(run=run,name=lost["name"],token=lost["token"],
                                          index=1,part=saved[0]))
        except HTTPError as exc:
            assert exc.code==409
        else:
            raise AssertionError("旧租约修改了检查点")
        with patch("quant.checkpoints.exposure", wraps=exposure) as calls:
            execute(url,replacement)
        stocks = repo.read_ref(dict(type="stocks",dataset=dataset,shard=replacement["shard"]))
        assert [call.args[0]["symbol"] for call in calls.call_args_list] == [s["symbol"] for s in stocks[2:]]

        assert work(url,run,"replacement")=="done"
        result = repo.inspect(run)
        for t in result["tasks"]:
            assert t["state"]=="done" and t["attempts"]==(2 if t["name"]==lost["name"] else 1)
        # Run an uninterrupted batch through the same checkpoint protocol.
        baseline = repo.create(dataset,3)
        while True:
            job = request(url,"claim",dict(run=baseline,version=VERSION,worker="reference"))
            if job["status"]=="done":
                break
            assert job["status"]=="work"
            assert job["checkpoints"] == []
            execute(url,job)
        assert result["ranking"] == repo.inspect(baseline)["ranking"]
        print(f"PASS run={run} 已完成分片保留，分片内已保存 2 只，接手仅算剩余 2 只，迟到提交返回 409，Master 重启后产出四组排名")
    finally:
        stop(http)

if __name__=="__main__":
    main()
