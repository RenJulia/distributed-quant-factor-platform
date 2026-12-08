import json
import uuid
from contextlib import contextmanager
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor
from .config import setting
from .dag import plan
from .version import VERSION
from .data import validated


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# 连接数据库，确保数据库相关写入一起生效。
@contextmanager
def transaction():
    db = pymysql.connect(host=setting("DB_HOST","127.0.0.1"), port=int(setting("DB_PORT",33316)),
                         user=setting("DB_USER","quant"), password=setting("DB_PASSWORD"),
                         database=setting("DB_NAME","quant"), charset="utf8mb4",
                         cursorclass=DictCursor, connect_timeout=8)
    try:
        with db.cursor() as c:
            yield c
        db.commit()
    finally:
        db.close()

# 执行schema里的建表操作
def init():
    with transaction() as c:
        for stmt in Path(__file__).with_name("schema.sql").read_text().split(";"):
            if stmt.strip():
                c.execute(stmt)

#将输入数据逐条分片写入数据库
def ingest(dataset, asof, source, rows, chunk):
    with transaction() as c:
        c.execute("INSERT INTO datasets VALUES (%s,%s,%s,0,0)", (dataset,asof,source))
        batch, n = [], 0
        calendar = None
        sql = "INSERT INTO stocks VALUES (%s,%s,%s,%s)"
        for raw in rows:
            row = validated(raw, asof)
            if calendar is None:
                calendar = row["dates"]
            elif calendar != row["dates"]:
                raise ValueError("同一股票快照的交易日期序列必须一致")
            batch.append((dataset, n//chunk, row["symbol"], encode(row)))
            n += 1
            if len(batch) == chunk:
                c.executemany(sql,batch)
                batch.clear()
        if not n:
            raise ValueError("空数据集")
        if batch:
            c.executemany(sql,batch)
        c.execute("UPDATE datasets SET shard_count=%s,stocks=%s WHERE id=%s",
                  ((n+chunk-1)//chunk,n,dataset))

#run命令的调用，通过调用dag.py 的 plan()将任务先后顺序写入数据库
def create(dataset, k):
    run = uuid.uuid4().hex
    with transaction() as c:
        c.execute("SELECT shard_count FROM datasets WHERE id=%s",(dataset,))
        found = c.fetchone()
        if not found:
            raise ValueError("未知数据集")
        c.execute("INSERT INTO runs(id,dataset,top_k) VALUES (%s,%s,%s)",(run,dataset,k))
        c.execute("INSERT INTO run_versions VALUES (%s,%s)",(run,VERSION))
        for name,kind,shard,order,deps in plan(found["shard_count"]):
            c.execute("INSERT INTO tasks(run_id,name,kind,shard,priority_no) VALUES (%s,%s,%s,%s,%s)",
                      (run,name,kind,shard,order))
            c.executemany("INSERT INTO edges VALUES (%s,%s,%s)",[(run,name,p) for p in deps])
    return run

# 查数据库，找出前置任务全部完成、当前可领取的任务
def claim(run, worker, lease, version):
    with transaction() as c:
        c.execute("SELECT dataset,top_k FROM runs WHERE id=%s FOR UPDATE",(run,))
        meta = c.fetchone()
        if not meta:
            raise KeyError(run)
        c.execute("SELECT version_hash FROM run_versions WHERE run_id=%s",(run,))
        saved = c.fetchone()
        if not saved or saved["version_hash"] != VERSION or version != VERSION:
            raise ValueError("策略或任务协议版本不符，请使用创建批次时的代码")
        c.execute("""UPDATE tasks SET state=IF(attempts>=3,'failed','pending'),token=NULL,
                     error_text='Worker lease expired' WHERE run_id=%s AND state='running'
                     AND expires<=NOW(6)""",(run,))
        c.execute("SELECT name,state FROM tasks WHERE run_id=%s AND (state='failed' OR name='merge')",(run,))
        terminal = c.fetchall()
        if any(r["state"] == "failed" for r in terminal):
            return {"status":"failed"}
        if any(r["name"]=="merge" and r["state"]=="done" for r in terminal):
            return {"status":"done"}
        c.execute("""SELECT t.name,t.kind,t.shard FROM tasks t WHERE t.run_id=%s AND t.state='pending'
            AND NOT EXISTS (SELECT 1 FROM edges e JOIN tasks p ON p.run_id=e.run_id AND p.name=e.parent
            WHERE e.run_id=t.run_id AND e.child=t.name AND p.state<>'done')
            ORDER BY t.priority_no LIMIT 1""",(run,))
        job = c.fetchone()
        if not job:
            return {"status":"wait"}
        token = uuid.uuid4().hex
        c.execute("""UPDATE tasks SET state='running',worker=%s,attempts=attempts+1,token=%s,
            expires=TIMESTAMPADD(SECOND,%s,NOW(6)) WHERE run_id=%s AND name=%s""",
            (worker,token,lease,run,job["name"]))
        c.execute("SELECT summary_json FROM tasks WHERE run_id=%s AND name=%s",(run,job["name"]))
        stored = c.fetchone()["summary_json"]
        job["checkpoints"] = [json.loads(block) for block in json.loads(stored)] if stored else []
        return dict(status="work",run=run,token=token,lease=lease,**job,**meta)

# 保存worker的阶段性计算成果
def checkpoint(run, name, token, index, part):
    """Append in sequence while the lease is valid. Readers see only committed blocks."""
    if type(index) is not int or index < 0 or type(part["end"]) is not int or part["end"] <= 0:
        raise ValueError("无效的检查点位置")
    with transaction() as c:
        c.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE", (run,))
        c.fetchone()
        # Store the serialized block as a string: a MySQL JSON number round-trip
        # can change the last bit before downstream reductions on a resumed Worker.
        c.execute("""UPDATE tasks SET summary_json=JSON_ARRAY_APPEND(
                     COALESCE(summary_json,JSON_ARRAY()), '$', %s)
                     WHERE run_id=%s AND name=%s AND token=%s AND state='running'
                     AND expires>NOW(6) AND COALESCE(JSON_LENGTH(summary_json),0)=%s""",
                  (encode(part),run,name,token,index))
        return bool(c.rowcount)

# 更新worker状态
def update(run,name,token,action,lease,result=None,summary=None,error=""):
    with transaction() as c:
        # Claim, completion and renewal acquire their locks in identical order.
        c.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE", (run,))
        c.fetchone()
        where = " WHERE run_id=%s AND name=%s AND token=%s AND state='running' AND expires>NOW(6)"
        key = (run,name,token)
        if action=="beat":
            c.execute("UPDATE tasks SET expires=TIMESTAMPADD(SECOND,%s,NOW(6))"+where,(lease,*key))
        elif action=="finish":
            c.execute("UPDATE tasks SET state='done',result=%s,summary_json=%s,token=NULL,error_text=NULL"+where,
                      (encode(result),encode(summary),*key))
            if c.rowcount and name=="merge":
                c.execute("UPDATE runs SET finished=NOW(6) WHERE id=%s",(run,))
        elif action=="error":
            c.execute("UPDATE tasks SET state=IF(attempts>=3,'failed','pending'),error_text=%s,token=NULL"+where,
                      (error[:500],*key))
        else:
            raise ValueError(action)
        return bool(c.rowcount)

# master的分发数据规模依据
def read_ref(ref, size=False):
    with transaction() as c:
        if ref["type"]=="stocks":
            field = "SUM(JSON_STORAGE_SIZE(payload)) AS n" if size else "payload"
            c.execute(f"SELECT {field} FROM stocks WHERE dataset=%s AND shard=%s"+
                      ("" if size else " ORDER BY symbol"),(ref["dataset"],ref["shard"]))
            return c.fetchone()["n"] if size else [json.loads(r["payload"]) for r in c]
        field = {"summary":"summary_json","result":"result"}[ref["type"]]
        expr = f"SUM(JSON_STORAGE_SIZE({field})) AS n" if size else field
        c.execute(f"SELECT {expr} FROM tasks WHERE run_id=%s AND "+
                  ("name=%s" if "name" in ref else "kind=%s")+
                  ("" if size else " ORDER BY priority_no"),(ref["run"],ref.get("name",ref.get("kind"))))
        if size:
            return c.fetchone()["n"]
        parts = [json.loads(r[field]) for r in c]
        return parts[0] if "name" in ref else parts

# 查看任务状态和最终结果
def inspect(run=None):
    with transaction() as c:
        if not run:
            c.execute("""SELECT r.id,r.dataset,d.source,d.stocks,CAST(d.asof_date AS CHAR) asof_date,
                CAST(r.created AS CHAR) created FROM runs r JOIN datasets d ON r.dataset=d.id
                ORDER BY r.created DESC LIMIT 50""")
            return c.fetchall()
        c.execute("""SELECT name,state,worker,attempts,error_text FROM tasks WHERE run_id=%s
                     ORDER BY priority_no""",(run,))
        tasks = c.fetchall()
        if not tasks:
            raise KeyError(run)
        c.execute("SELECT result FROM tasks WHERE run_id=%s AND name='merge'",(run,))
        result = c.fetchone()["result"]
        return {"tasks":tasks,"ranking":json.loads(result) if result else {}}
