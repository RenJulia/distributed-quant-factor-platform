import json
import logging
from contextlib import contextmanager
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor
from ..config import setting
from ..common.tasks import TaskLease


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


# 连接数据库，确保数据库相关写入一起生效。
@contextmanager
def transaction():
    db = pymysql.connect(host=setting("DB_HOST","127.0.0.1"), port=int(setting("DB_PORT",33317)),
                         user=setting("DB_USER","quant"), password=setting("DB_PASSWORD"),
                         database=setting("DB_NAME","quant"), charset="utf8mb4",
                         cursorclass=DictCursor, connect_timeout=8, autocommit=False)
    try:
        with db.cursor() as c:
            yield c
        db.commit()
    except BaseException:
        # 连接中断时回滚也可能失败，保留最初的异常交给调用方处理。
        try:
            db.rollback()
        except Exception:
            logging.exception("MySQL rollback failed")
        raise
    finally:
        try:
            db.close()
        except Exception:
            logging.exception("MySQL close failed")


def init():
    """Create the current schema without modifying an older installation."""
    with transaction() as c:
        c.execute("SHOW TABLES LIKE 'runs'")
        if c.fetchone():
            c.execute("SHOW COLUMNS FROM runs")
            if not {"dataset_version", "date_ranges"} <= {row["Field"] for row in c}:
                raise RuntimeError("旧版数据库需要先迁移，请勿直接初始化")
        for schema in ("schema.sql", "research.sql", "monitoring.sql"):
            for stmt in Path(__file__).with_name(schema).read_text().split(";"):
                if stmt.strip():
                    c.execute(stmt)


def lock_run(cursor, run):
    # FOR UPDATE 会给当前批次对应的数据库记录加锁。
    cursor.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE", (run,))
    cursor.fetchone()


READY = """t.state='pending' AND NOT EXISTS (
    SELECT 1 FROM edges e JOIN tasks p ON p.run_id=e.run_id AND p.name=e.parent
    WHERE e.run_id=t.run_id AND e.child=t.name AND p.state<>'done')"""

ACTIVE_LEASE = "run_id=%s AND name=%s AND token=%s AND state='running' AND expires>NOW(6)"


# 更新worker状态
def update(run,name,token,action,error=""):
    with transaction() as c:
        # Claim, completion and error reporting acquire their locks in identical order.
        lock_run(c, run)
        where = " WHERE " + ACTIVE_LEASE
        key = (run,name,token)
        if action=="database_error":
            # 数据库操作已独立处理，撤销本次领取计数，不再重新执行策略。
            c.execute("""UPDATE tasks SET state='failed',attempts=attempts-1,
                         error_text=%s,token=NULL""" + where, (error[:500], *key))
        elif action=="error":
            c.execute("UPDATE tasks SET state=IF(attempts>=3,'failed','pending'),error_text=%s,token=NULL"+where,
                      (error[:500],*key))
        else:
            raise ValueError(action)
        return bool(c.rowcount)

def runs():
    with transaction() as c:
        c.execute("""SELECT r.id,r.dataset,d.source,d.stocks,CAST(d.asof_date AS CHAR) asof_date,
            CAST(r.created AS CHAR) created,
            (SELECT JSON_OBJECTAGG(selection_no,title) FROM research_selections WHERE run_id=r.id) titles,
            (SELECT COUNT(*) FROM tasks WHERE run_id=r.id) task_count,
            EXISTS(SELECT 1 FROM tasks WHERE run_id=r.id AND state='done' AND attempts=0) reused,
            CASE WHEN r.finished IS NULL THEN 'running'
                 WHEN EXISTS(SELECT 1 FROM tasks WHERE run_id=r.id AND state='failed') THEN 'failed'
                 ELSE 'done' END state
            FROM runs r JOIN datasets d ON r.dataset=d.id
            ORDER BY r.created DESC LIMIT 50""")
        rows = c.fetchall()
        for row in rows:
            titles = json.loads(row["titles"] or "{}")
            row["titles"] = [titles[k] for k in sorted(titles, key=int)]
            row["title"] = titles.get("0")
            row["strategy_count"] = len(titles)
            row["reused"] = bool(row["reused"])
        return rows


def register_market(dataset, source, asof, symbols, partitions):
    with transaction() as c:
        c.execute("INSERT INTO datasets VALUES (%s,%s,%s,%s,%s)",
                  (dataset,asof,source,partitions,symbols))


def market_source(dataset):
    with transaction() as c:
        c.execute("SELECT source FROM datasets WHERE id=%s", (dataset,))
        row = c.fetchone()
        return row["source"] if row else ""


def datasets():
    with transaction() as c:
        c.execute("""SELECT id,source,stocks,CAST(asof_date AS CHAR) AS asof FROM datasets d
                     WHERE source LIKE 'parquet:%%'
                     ORDER BY id""")
        return list(c)

def _insert_plan(c, run, plan):
    c.executemany("""INSERT INTO research_selections(run_id,selection_no,title,source,params)
                     VALUES (%s,%s,%s,%s,%s)""",
                  [(run,i,x["title"],x["source"],encode(x["params"]))
                   for i,x in enumerate(plan["selections"])])
    c.executemany("""INSERT INTO research_stages
                     (run_id,stage_id,method,label,split_by,owner,inputs,options,public_operator,version,uses_json)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  [(run,key,x["method"],x["label"],x["by"],x["owner"],encode(x["inputs"]),
                    encode(x["options"]) if "public" in x else None,
                    x.get("public"),x.get("version"),encode(x["uses"]))
                   for key,x in plan["stages"].items()])


def _stage(row):
    stage = dict(method=row["method"], label=row["label"], by=row["split_by"], owner=row["owner"],
                 inputs=json.loads(row["inputs"]), uses=json.loads(row["uses_json"]))
    if row["public_operator"] is not None:
        stage.update(public=row["public_operator"], version=row["version"], options=json.loads(row["options"]))
    return stage


def recovery_inputs(run):
    """Load a closed failed batch without exposing strategy sources to the browser."""
    with transaction() as c:
        c.execute("""SELECT dataset,dataset_version,date_ranges FROM runs WHERE id=%s
                     AND finished IS NOT NULL AND EXISTS (
                         SELECT 1 FROM tasks WHERE run_id=runs.id AND state='failed')""", (run,))
        row = c.fetchone()
        if not row:
            raise ValueError("请选择已结束且包含失败任务的批次")
        c.execute("SELECT source,params FROM research_selections WHERE run_id=%s ORDER BY selection_no", (run,))
        selections = [dict(source=s["source"], params=json.loads(s["params"])) for s in c]
        c.execute("SELECT * FROM research_stages WHERE run_id=%s", (run,))
        stages = {s["stage_id"]: _stage(s) for s in c}
        c.execute("""SELECT t.name,t.kind,t.result,n.instrument_id FROM tasks t
                     JOIN research_task_specs n USING(run_id,name)
                     WHERE t.run_id=%s AND t.state='done' AND t.result IS NOT NULL""", (run,))
        done = {t["name"]: (t["kind"], t["instrument_id"], json.loads(t["result"])) for t in c}
    return row["dataset"], dict(dataset_version=row["dataset_version"], dates=json.loads(row["date_ranges"]),
                                selections=selections, stages=stages), done


def create_research_run(run, dataset, definitions, nodes, order, edges, *, reused=None):
    with transaction() as c:
        c.execute("INSERT INTO runs(id,dataset,dataset_version,date_ranges) VALUES (%s,%s,%s,%s)",
                  (run,dataset,definitions["dataset_version"],encode(definitions["dates"])))
        _insert_plan(c, run, definitions)
        c.executemany("INSERT INTO tasks(run_id,name,kind,priority_no) VALUES (%s,%s,%s,%s)",
                      [(run,name,nodes[name].kind,priority) for priority,name in enumerate(order)])
        c.executemany("""INSERT INTO research_task_specs (run_id,name,selection_no,instrument_id,total_units)
                          VALUES (%s,%s,%s,%s,%s)""",
                      [(run,name,nodes[name].selection_no,nodes[name].instrument_id,nodes[name].total_units)
                       for name in order])
        c.executemany("INSERT INTO edges VALUES (%s,%s,%s)", [(run,child,parent) for parent,child in edges])
        if reused:
            c.executemany("UPDATE tasks SET state='done',result=%s WHERE run_id=%s AND name=%s",
                          [(encode(value),run,name) for name,value in reused.items()])

def _recover(c, run):
    c.execute("""UPDATE tasks SET state=IF(attempts>=3,'failed','pending'),token=NULL,
                 error_text='Worker lease expired' WHERE run_id=%s AND state='running'
                 AND expires<=NOW(6)""", (run,))
    if c.rowcount:
        logging.warning("任务执行超时 run=%s tasks=%s", run, c.rowcount)
    while c.execute("""UPDATE tasks t JOIN edges e ON e.run_id=t.run_id AND e.child=t.name
        JOIN tasks p ON p.run_id=e.run_id AND p.name=e.parent
        SET t.state='blocked',t.error_text='上游任务未成功'
        WHERE t.run_id=%s AND t.state='pending' AND p.state IN ('failed','blocked')""", (run,)):
        pass
    c.execute("""UPDATE runs r SET r.finished=NOW(6) WHERE r.id=%s AND r.finished IS NULL
                 AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.run_id=r.id
                                 AND t.state IN ('pending','running'))""", (run,))


def _active_runs(c):
    c.execute("""SELECT r.id FROM runs r
                 WHERE r.finished IS NULL ORDER BY r.created,r.id""")
    return [row["id"] for row in c]


def active_runs():
    with transaction() as c:
        return _active_runs(c)


def recover_and_measure(run):
    with transaction() as c:
        lock_run(c, run)
        _recover(c, run)
        c.execute(f"""SELECT COUNT(*) AS n,COUNT(CASE WHEN t.state='pending' THEN 1 END) AS ready
                      FROM tasks t
                      WHERE run_id=%s AND (t.state='running' OR ({READY}))""", (run,))
        return c.fetchone()


def claim_candidates(host, slots, memory):
    # 领取时使用本次资源快照。没有活动批次时不写机器表。
    with transaction() as c:
        runs = _active_runs(c)
        if runs:
            c.execute("""INSERT INTO research_hosts VALUES (%s,%s,%s,NOW(6))
                         ON DUPLICATE KEY UPDATE memory_mb=%s,slots=%s,seen=NOW(6)""",
                      (host,memory,slots,memory,slots))
        return runs


def claim_task(run, host, worker, memory, lease_seconds, token):
    with transaction() as c:
        lock_run(c, run)
        c.execute(f"""SELECT t.name,t.kind,t.attempts,n.selection_no,n.instrument_id,n.total_units
                      FROM tasks t JOIN research_task_specs n USING(run_id,name)
                      LEFT JOIN task_rejections j ON j.run_id=t.run_id AND j.name=t.name AND j.host=%s
                      WHERE t.run_id=%s AND ({READY})
                      AND (j.host IS NULL OR j.budget_mb<%s)
                      ORDER BY t.priority_no LIMIT 1""", (host,run,memory))
        # 按拓扑排序编号下发任务
        task = c.fetchone()
        if task is None:
            return None
        c.execute("""UPDATE tasks SET state='running',worker=%s,attempts=attempts+1,token=%s,
                     expires=TIMESTAMPADD(SECOND,%s,NOW(6)),error_text=NULL WHERE run_id=%s AND name=%s""",
                  (worker,token,lease_seconds,run,task["name"]))
        task["attempts"] += 1
        return task


def load_inputs(run, name):
    with transaction() as c:
        # Only private methods need strategy source and parameters.
        c.execute("""SELECT r.dataset_version,r.date_ranges,s.*,q.source,q.params
                     FROM tasks t JOIN runs r ON r.id=t.run_id
                     JOIN research_stages s ON s.run_id=t.run_id AND s.stage_id=t.kind
                     LEFT JOIN research_selections q ON q.run_id=s.run_id AND q.selection_no=s.owner
                       AND s.public_operator IS NULL AND s.method IS NOT NULL
                     WHERE t.run_id=%s AND t.name=%s""", (run,name))
        row = c.fetchone()
        if not row:
            raise KeyError((run, name))
        stages = {row["stage_id"]: _stage(row)}
        selections = {}
        if row["source"] is not None:
            selections[row["owner"]] = dict(source=row["source"], params=json.loads(row["params"]))
        plan = dict(dataset_version=row["dataset_version"], dates=json.loads(row["date_ranges"]),
                    stages=stages, selections=selections)
        c.execute("""SELECT p.kind,p.priority_no,p.result,s.split_by FROM edges e
                     JOIN tasks p ON p.run_id=e.run_id AND p.name=e.parent
                     JOIN research_stages s ON s.run_id=p.run_id AND s.stage_id=p.kind
                     WHERE e.run_id=%s AND e.child=%s""", (run,name))
        parents = c.fetchall()
        for parent in parents:
            stages[parent["kind"]] = {"by": parent["split_by"]}
        # Avoid MySQL filesort on wide JSON results. The cursor is already buffered.
        upstream = [(parent["kind"], json.loads(parent["result"]))
                    for parent in sorted(parents, key=lambda row: row["priority_no"])]
    return plan, upstream


def _lock_current_lease(c, lease):
    lock_run(c, lease.run_id)
    c.execute("SELECT 1 FROM tasks WHERE " + ACTIVE_LEASE + " FOR UPDATE",
              (lease.run_id, lease.task_name, lease.token))
    return c.fetchone() is not None

# 结果写入mysql
def finish_task(lease: TaskLease, result):
    with transaction() as c:
        if not _lock_current_lease(c, lease):
            return False
        # 结果和完成状态在同一个事务中提交，异常由 transaction 统一回滚。
        c.execute("""UPDATE tasks SET state='done',result=%s,token=NULL,error_text=NULL
                     WHERE run_id=%s AND name=%s""", (encode(result),lease.run_id,lease.task_name))
    return True


def reject_task(lease: TaskLease, host, budget_mb, reason):
    key = lease.run_id, lease.task_name
    with transaction() as c:
        if not _lock_current_lease(c, lease):
            return False
        c.execute("""INSERT INTO task_rejections VALUES (%s,%s,%s,%s,%s)
                     ON DUPLICATE KEY UPDATE budget_mb=%s,reason=%s""",
                  (*key,host,budget_mb,reason,budget_mb,reason))
        c.execute("""UPDATE tasks SET state='pending',worker=NULL,token=NULL,attempts=attempts-1,error_text=%s
                     WHERE run_id=%s AND name=%s""", (reason,*key))
    return True


def research_snapshot(run):
    with transaction() as c:
        c.execute("""SELECT s.title, TIMESTAMPDIFF(MICROSECOND,r.created,COALESCE(r.finished,NOW(6))) elapsed_us
                     FROM research_selections s JOIN runs r ON s.run_id=r.id
                     WHERE s.run_id=%s ORDER BY s.selection_no""", (run,))
        selections = list(c)
        titles = [row["title"] for row in selections]
        if not titles:
            return None
        c.execute("SELECT stage_id,label,uses_json,split_by FROM research_stages WHERE run_id=%s", (run,))
        stages = {row["stage_id"]: (row["label"], json.loads(row["uses_json"]), row["split_by"]) for row in c}
        c.execute("""SELECT t.name,t.kind,t.state,t.worker,t.attempts,t.error_text,n.instrument_id,n.total_units,
                     n.selection_no,0 AS completed_units
                     FROM tasks t JOIN research_task_specs n USING(run_id,name) WHERE t.run_id=%s ORDER BY t.priority_no""",
                  (run,))
        nodes = list(c)
        c.execute("SELECT parent,child FROM edges WHERE run_id=%s", (run,))
        edges = list(c)
        c.execute("SELECT name,result FROM tasks WHERE run_id=%s AND name LIKE '%%/report' AND state='done'", (run,))
        results = {row["name"]:json.loads(row["result"]) for row in c}
        c.execute("""SELECT n.name FROM research_task_specs n WHERE n.run_id=%s AND NOT EXISTS (
                     SELECT 1 FROM research_hosts h WHERE h.slots>0 AND h.seen>NOW(6)-INTERVAL 10 SECOND
                     AND h.memory_mb>0 AND NOT EXISTS (
                         SELECT 1 FROM task_rejections j WHERE j.run_id=n.run_id AND j.name=n.name
                         AND j.host=h.host AND j.budget_mb>=h.memory_mb))""", (run,))
        no_capacity = {row["name"] for row in c}
        c.execute("""SELECT host,slots,memory_mb FROM research_hosts
                     WHERE seen>NOW(6)-INTERVAL 10 SECOND ORDER BY host""")
        hosts = list(c)
    for node in nodes:
        node["stage_label"], node["uses"], node["split_by"] = stages[node["kind"]]
    return {
        "tasks": nodes, "edges": edges, "results": results, "strategies": titles,
        "elapsed_seconds": selections[0]["elapsed_us"] / 1_000_000,
        "no_capacity": no_capacity, "hosts_online": bool(hosts), "hosts": hosts,
    }


def init_monitoring():
    """Add the optional time series on existing workbench databases."""
    with transaction() as c:
        c.execute(Path(__file__).with_name("monitoring.sql").read_text())


def record_samples(samples):
    """Attribute a process sample only to active runs with assignments on this worker."""
    with transaction() as c:
        # Read without locking the scheduler's task rows. Use the same DB clock as runs.created.
        c.execute("""SELECT t.run_id,t.worker,NOW(6) sampled,
                     SUM(t.state='done') completed,SUM(t.state='running') busy
                     FROM runs r JOIN tasks t ON t.run_id=r.id
                     WHERE r.finished IS NULL AND BINARY t.worker IN %s
                     GROUP BY t.run_id,t.worker""", (tuple(samples),))
        rows = [(r["run_id"], r["sampled"], r["worker"], *samples[r["worker"]],
                 r["completed"], r["busy"]) for r in c]
        if rows:
            c.executemany("""INSERT INTO worker_samples(run_id,sampled,worker,cpu,rss,completed,busy)
                             VALUES (%s,%s,%s,%s,%s,%s,%s)""", rows)


def worker_samples(run):
    with transaction() as c:
        c.execute("""SELECT s.worker, TIMESTAMPDIFF(MICROSECOND,r.created,s.sampled) DIV 1000 ms,
                     s.cpu,s.rss,s.completed,s.busy FROM worker_samples s JOIN runs r ON r.id=s.run_id
                     WHERE s.run_id=%s ORDER BY s.sampled DESC,s.worker LIMIT 12000""", (run,))
        return list(reversed(c.fetchall()))
