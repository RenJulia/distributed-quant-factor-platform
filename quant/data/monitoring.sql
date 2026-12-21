CREATE TABLE IF NOT EXISTS worker_samples (
 run_id CHAR(32) NOT NULL,
 sampled DATETIME(6) NOT NULL,
 worker VARCHAR(120) NOT NULL,
 cpu DOUBLE NOT NULL,
 rss BIGINT NOT NULL,
 completed INT NOT NULL,
 busy INT NOT NULL,
 PRIMARY KEY(run_id, sampled, worker),
 FOREIGN KEY(run_id) REFERENCES runs(id) ON DELETE CASCADE
) ENGINE=InnoDB
