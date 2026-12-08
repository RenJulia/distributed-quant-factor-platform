CREATE TABLE IF NOT EXISTS datasets (
 id VARCHAR(64) PRIMARY KEY, asof_date DATE NOT NULL, source VARCHAR(120) NOT NULL,
 shard_count INT NOT NULL, stocks INT NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS stocks (
 dataset VARCHAR(64) NOT NULL, shard INT NOT NULL, symbol VARCHAR(64) NOT NULL,
 payload JSON NOT NULL, PRIMARY KEY(dataset,symbol), INDEX(dataset,shard),
 FOREIGN KEY(dataset) REFERENCES datasets(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS runs (
 id CHAR(32) PRIMARY KEY, dataset VARCHAR(64) NOT NULL, top_k INT NOT NULL,
 created DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), finished DATETIME(6),
 FOREIGN KEY(dataset) REFERENCES datasets(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS tasks (
 run_id CHAR(32) NOT NULL, name VARCHAR(80) NOT NULL, kind VARCHAR(20) NOT NULL,
 shard INT NOT NULL, priority_no INT NOT NULL, state VARCHAR(12) NOT NULL DEFAULT 'pending',
 worker VARCHAR(120), token CHAR(32), expires DATETIME(6), attempts INT NOT NULL DEFAULT 0,
 error_text VARCHAR(500), result JSON, summary_json JSON,
 PRIMARY KEY(run_id,name), INDEX(run_id,state,priority_no),
 FOREIGN KEY(run_id) REFERENCES runs(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS edges (
 run_id CHAR(32) NOT NULL, child VARCHAR(80) NOT NULL, parent VARCHAR(80) NOT NULL,
 PRIMARY KEY(run_id,child,parent),
 FOREIGN KEY(run_id,child) REFERENCES tasks(run_id,name),
 FOREIGN KEY(run_id,parent) REFERENCES tasks(run_id,name)
) ENGINE=InnoDB
;
CREATE TABLE IF NOT EXISTS run_versions (
 run_id CHAR(32) PRIMARY KEY, version_hash CHAR(64) NOT NULL,
 FOREIGN KEY(run_id) REFERENCES runs(id)
) ENGINE=InnoDB
