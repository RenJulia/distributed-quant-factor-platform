CREATE TABLE IF NOT EXISTS daily_bars (
 dataset_id VARCHAR(64) NOT NULL, instrument_id VARCHAR(64) NOT NULL, trade_date DATE NOT NULL,
 close_price DOUBLE, daily_return DOUBLE,
 PRIMARY KEY(dataset_id,instrument_id,trade_date),
 FOREIGN KEY(dataset_id) REFERENCES datasets(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS research_submissions (
 run_id CHAR(32) PRIMARY KEY, definition JSON NOT NULL,
 FOREIGN KEY(run_id) REFERENCES runs(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS research_task_specs (
 run_id CHAR(32) NOT NULL, name VARCHAR(80) NOT NULL, selection_no INT NOT NULL,
 instrument_id VARCHAR(64), total_units INT NOT NULL,
 PRIMARY KEY(run_id,name), FOREIGN KEY(run_id,name) REFERENCES tasks(run_id,name)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS research_blocks (
 run_id CHAR(32) NOT NULL, name VARCHAR(80) NOT NULL, end_offset INT NOT NULL, payload LONGTEXT NOT NULL,
 PRIMARY KEY(run_id,name,end_offset), FOREIGN KEY(run_id,name) REFERENCES tasks(run_id,name)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS research_hosts (
 host VARCHAR(96) PRIMARY KEY, memory_mb INT NOT NULL, slots INT NOT NULL, seen DATETIME(6) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS task_rejections (
 run_id CHAR(32) NOT NULL, name VARCHAR(80) NOT NULL, host VARCHAR(96) NOT NULL,
 budget_mb INT NOT NULL, reason VARCHAR(500) NOT NULL,
 PRIMARY KEY(run_id,name,host), FOREIGN KEY(run_id,name) REFERENCES tasks(run_id,name)
) ENGINE=InnoDB
