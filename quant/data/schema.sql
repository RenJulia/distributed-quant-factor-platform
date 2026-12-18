CREATE TABLE IF NOT EXISTS datasets (
 id VARCHAR(64) PRIMARY KEY, asof_date DATE NOT NULL, source VARCHAR(120) NOT NULL,
 shard_count INT NOT NULL, stocks INT NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS runs (
 id CHAR(32) PRIMARY KEY, dataset VARCHAR(64) NOT NULL,
 dataset_version VARCHAR(120) NOT NULL, date_ranges JSON NOT NULL,
 created DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), finished DATETIME(6),
 FOREIGN KEY(dataset) REFERENCES datasets(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS research_selections (
 run_id CHAR(32) NOT NULL, selection_no INT NOT NULL, title VARCHAR(100) NOT NULL,
 source MEDIUMTEXT NOT NULL, params JSON NOT NULL,
 PRIMARY KEY(run_id,selection_no), FOREIGN KEY(run_id) REFERENCES runs(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS research_stages (
 run_id CHAR(32) NOT NULL, stage_id VARCHAR(20) NOT NULL, method TEXT,
 label VARCHAR(100) NOT NULL, split_by VARCHAR(12) NOT NULL, owner INT NOT NULL,
 inputs JSON NOT NULL, options JSON, public_operator VARCHAR(100), version INT, uses_json JSON NOT NULL,
 PRIMARY KEY(run_id,stage_id),
 FOREIGN KEY(run_id,owner) REFERENCES research_selections(run_id,selection_no)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS tasks (
 run_id CHAR(32) NOT NULL, name VARCHAR(80) NOT NULL, kind VARCHAR(20) NOT NULL,
 priority_no INT NOT NULL, state VARCHAR(12) NOT NULL DEFAULT 'pending',
 worker VARCHAR(120), token CHAR(32), expires DATETIME(6), attempts INT NOT NULL DEFAULT 0,
 error_text VARCHAR(500), result JSON,
 PRIMARY KEY(run_id,name), INDEX(run_id,state,priority_no),
 CONSTRAINT task_stage FOREIGN KEY(run_id,kind) REFERENCES research_stages(run_id,stage_id),
 FOREIGN KEY(run_id) REFERENCES runs(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS edges (
 run_id CHAR(32) NOT NULL, child VARCHAR(80) NOT NULL, parent VARCHAR(80) NOT NULL,
 PRIMARY KEY(run_id,child,parent),
 FOREIGN KEY(run_id,child) REFERENCES tasks(run_id,name),
 FOREIGN KEY(run_id,parent) REFERENCES tasks(run_id,name)
) ENGINE=InnoDB;
