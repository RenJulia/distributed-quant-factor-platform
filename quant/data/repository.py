import json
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
        for schema in ("schema.sql", "research.sql"):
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
def update(run,name,token,action,lease,error=""):
    with transaction() as c:
        # Claim, completion and renewal acquire their locks in identical order.
        lock_run(c, run)
        where = " WHERE " + ACTIVE_LEASE
        key = (run,name,token)
        if action=="beat":
            c.execute("UPDATE tasks SET expires=TIMESTAMPADD(SECOND,%s,NOW(6))"+where,(lease,*key))
        elif action=="error":
            c.execute("UPDATE tasks SET state=IF(attempts>=3,'failed','pending'),error_text=%s,token=NULL"+where,
                      (error[:500],*key))
        else:
            raise ValueError(action)
        return bool(c.rowcount)

def runs():
    with transaction() as c:
        c.execute("""SELECT r.id,r.dataset,d.source,d.stocks,CAST(d.asof_date AS CHAR) asof_date,
            CAST(r.created AS CHAR) created FROM runs r JOIN datasets d ON r.dataset=d.id
            JOIN research_submissions s ON s.run_id=r.id
            ORDER BY r.created DESC LIMIT 50""")
        return c.fetchall()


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

# runs	批次编号、数据集、起止时间	
# research_submissions	策略源码、参数、完整计算计划
# tasks	任务状态、执行者、结果、尝试次数	
# research_task_specs	每个任务对应的策略和分区	
# edges	任务之间的依赖关系
def create_research_run(run, dataset, definitions, nodes, order, edges):
    with transaction() as c:
        c.execute("INSERT INTO runs(id,dataset) VALUES (%s,%s)", (run,dataset))
        c.execute("INSERT INTO research_submissions VALUES (%s,%s)", (run,encode(definitions)))
        c.executemany("INSERT INTO tasks(run_id,name,kind,priority_no) VALUES (%s,%s,%s,%s)",
                      [(run,name,nodes[name].kind,priority) for priority,name in enumerate(order)])
        c.executemany("""INSERT INTO research_task_specs (run_id,name,selection_no,instrument_id,total_units)
                          VALUES (%s,%s,%s,%s,%s)""",
                      [(run,name,nodes[name].selection_no,nodes[name].instrument_id,nodes[name].total_units)
                       for name in order])
        c.executemany("INSERT INTO edges VALUES (%s,%s,%s)", [(run,child,parent) for parent,child in edges])

# 记录机器容量
def register_host(host, slots, memory):
    with transaction() as c:
        c.execute("""INSERT INTO research_hosts VALUES (%s,%s,%s,NOW(6))
                     ON DUPLICATE KEY UPDATE memory_mb=%s,slots=%s,seen=NOW(6)""",
                  (host,memory,slots,memory,slots))


def _recover(c, run):
    c.execute("""UPDATE tasks SET state=IF(attempts>=3,'failed','pending'),token=NULL,
                 error_text='Worker lease expired' WHERE run_id=%s AND state='running'
                 AND expires<=NOW(6)""", (run,))
    while c.execute("""UPDATE tasks t JOIN edges e ON e.run_id=t.run_id AND e.child=t.name
        JOIN tasks p ON p.run_id=e.run_id AND p.name=e.parent
        SET t.state='blocked',t.error_text='上游任务未成功'
        WHERE t.run_id=%s AND t.state='pending' AND p.state IN ('failed','blocked')""", (run,)):
        pass
    c.execute("""UPDATE runs r SET r.finished=NOW(6) WHERE r.id=%s AND r.finished IS NULL
                 AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.run_id=r.id
                                 AND t.state IN ('pending','running'))""", (run,))


def _active_runs(c):
    c.execute("""SELECT r.id FROM runs r JOIN research_submissions rr ON rr.run_id=r.id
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


def claim_candidates(host, slot):
    with transaction() as c:
        c.execute("""SELECT memory_mb FROM research_hosts WHERE host=%s AND slots>%s
                     AND seen>NOW(6)-INTERVAL 10 SECOND""", (host,slot))
        capacity = c.fetchone()
        return (capacity["memory_mb"], _active_runs(c)) if capacity else (None, [])


def claim_task(run, host, worker, memory, lease_seconds, token):
    with transaction() as c:
        lock_run(c, run)
        c.execute(f"""SELECT t.name,t.kind,n.selection_no,n.instrument_id,n.total_units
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
        return task


def load_inputs(run, name):
    with transaction() as c:
        c.execute("SELECT definition FROM research_submissions WHERE run_id=%s", (run,))
        plan = json.loads(c.fetchone()["definition"])
        c.execute("""SELECT p.kind,p.priority_no,p.result FROM edges e JOIN tasks p ON p.run_id=e.run_id AND p.name=e.parent
                     WHERE e.run_id=%s AND e.child=%s""", (run,name))
        # Avoid MySQL filesort on wide JSON results. The cursor is already buffered.
        upstream = [(parent["kind"], json.loads(parent["result"]))
                    for parent in sorted(c, key=lambda row: row["priority_no"])]
    return plan, upstream


def _lock_current_lease(c, lease):
    lock_run(c, lease.run_id)
    c.execute("SELECT 1 FROM tasks WHERE " + ACTIVE_LEASE + " FOR UPDATE",
              (lease.run_id, lease.task_name, lease.token))
    return c.fetchone() is not None


def finish_task(lease: TaskLease, result):
    with transaction() as c:
        if not _lock_current_lease(c, lease):
            return False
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
        c.execute("SELECT definition FROM research_submissions WHERE run_id=%s", (run,))
        meta = c.fetchone()
        if not meta:
            return None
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
        c.execute("SELECT 1 FROM research_hosts WHERE seen>NOW(6)-INTERVAL 10 SECOND LIMIT 1")
        hosts_online = bool(c.fetchone())
    plan = json.loads(meta["definition"])
    titles = [item["title"] for item in plan["selections"]]
    for node in nodes:
        stage = plan["stages"][node["kind"]]
        node.update(stage_label=stage["label"], uses=stage["uses"])
    return {
        "tasks": nodes, "edges": edges, "results": results, "strategies": titles,
        "no_capacity": no_capacity, "hosts_online": hosts_online,
    }
