-- Statements are separated by lines containing only '--;'.

CREATE TABLE IF NOT EXISTS readings (
    sensor_id       text             NOT NULL,
    site            text             NOT NULL,
    ts              timestamptz      NOT NULL,
    seq             bigint           NOT NULL,
    temperature_c   double precision NOT NULL,
    vibration_mm_s  double precision NOT NULL,
    ingested_at     timestamptz      NOT NULL DEFAULT now(),
    -- One row per sensor per moment. Sending the same reading twice can't create a duplicate.
    PRIMARY KEY (sensor_id, ts)
)
--;
-- A tiny index that makes "between time A and time B" queries fast.
CREATE INDEX IF NOT EXISTS readings_ts_brin ON readings USING brin (ts)
--;
CREATE INDEX IF NOT EXISTS readings_site_ts ON readings (site, ts)
--;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{{APP_USER}}') THEN
        CREATE ROLE {{APP_USER}} LOGIN;
    END IF;
END
$$
--;
-- Lets this role log in with IAM tokens instead of a password.
GRANT rds_iam TO {{APP_USER}}
--;
GRANT CONNECT ON DATABASE {{DB_NAME}} TO {{APP_USER}}
--;
GRANT USAGE ON SCHEMA public TO {{APP_USER}}
--;
-- Least privilege: the app can read and add rows, never change or delete them.
GRANT SELECT, INSERT ON readings TO {{APP_USER}}