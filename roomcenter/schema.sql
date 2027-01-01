-- A channel, profile and room must belong to the same tenant, even on a bad API call.
CREATE TABLE IF NOT EXISTS tenants(
    id text PRIMARY KEY, name text UNIQUE NOT NULL, key_hash text UNIQUE NOT NULL,
    model_secret text, created bigint NOT NULL
);
CREATE TABLE IF NOT EXISTS nodes(
    id text PRIMARY KEY, name text UNIQUE NOT NULL, key_hash text UNIQUE NOT NULL,
    capacity int NOT NULL CHECK(capacity BETWEEN 1 AND 500),
    seen bigint NOT NULL DEFAULT 0, online_count int NOT NULL DEFAULT 0,
    error text NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS channels(
    id text PRIMARY KEY, tenant_id text NOT NULL REFERENCES tenants(id),
    name text NOT NULL, bot_name text NOT NULL, robot_secret text NOT NULL,
    robot_hash text NOT NULL UNIQUE, hook_hash text NOT NULL UNIQUE,
    last_event bigint NOT NULL DEFAULT 0,
    UNIQUE (tenant_id,name), UNIQUE(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS profiles(
    id text PRIMARY KEY, tenant_id text NOT NULL REFERENCES tenants(id),
    name text NOT NULL, model text NOT NULL, instructions text NOT NULL, skill text NOT NULL,
    UNIQUE(tenant_id,name), UNIQUE(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS rooms(
    id text PRIMARY KEY, tenant_id text NOT NULL REFERENCES tenants(id),
    channel_id text NOT NULL, profile_id text NOT NULL,
    node_id text REFERENCES nodes(id), room_type int NOT NULL CHECK(room_type IN (1,3)),
    group_name text NOT NULL, remark text NOT NULL DEFAULT '',
    target text GENERATED ALWAYS AS (coalesce(nullif(remark,''),group_name)) STORED,
    enabled boolean NOT NULL DEFAULT false, live boolean NOT NULL DEFAULT false,
    mode text NOT NULL CHECK (mode IN ('always','adaptive')),
    generation int NOT NULL DEFAULT 1, thread_id text,
    cursor_seq bigint NOT NULL DEFAULT 0, last_event bigint NOT NULL DEFAULT 0,
    agent_seen bigint NOT NULL DEFAULT 0, node_state text NOT NULL DEFAULT 'stopped',
    active_run text, lease_until bigint NOT NULL DEFAULT 0, fault text NOT NULL DEFAULT '',
    wake_at bigint, wake_note text, created bigint NOT NULL,
    UNIQUE(channel_id,group_name), UNIQUE(channel_id,target),
    FOREIGN KEY (tenant_id,channel_id) REFERENCES channels(tenant_id,id),
    FOREIGN KEY (tenant_id,profile_id) REFERENCES profiles(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS messages(
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, room_id text NOT NULL REFERENCES rooms(id),
    kind text NOT NULL, sender text NOT NULL, body text NOT NULL, mentioned boolean NOT NULL,
    media_type int NOT NULL DEFAULT 1, received bigint NOT NULL, upstream_id text, fingerprint text,
    UNIQUE(room_id,upstream_id)
);
CREATE INDEX IF NOT EXISTS room_seq ON messages(room_id,seq);
CREATE INDEX IF NOT EXISTS no_id_events ON messages(room_id,fingerprint,received) WHERE upstream_id IS NULL;
CREATE TABLE IF NOT EXISTS runs(
    id text PRIMARY KEY, room_id text NOT NULL REFERENCES rooms(id),
    first_seq bigint NOT NULL, last_seq bigint NOT NULL,
    state text NOT NULL, started bigint NOT NULL, finished bigint, tokens bigint NOT NULL DEFAULT 0,
    UNIQUE(room_id,id)
);
CREATE INDEX IF NOT EXISTS runs_room_time ON runs(room_id,started DESC);
CREATE TABLE IF NOT EXISTS replies(
    id text PRIMARY KEY, room_id text NOT NULL, run_id text NOT NULL,
    anchor bigint NOT NULL, body text NOT NULL, state text NOT NULL, command_id text,
    created bigint NOT NULL, changed bigint NOT NULL, tries int NOT NULL DEFAULT 0,
    generation int NOT NULL, UNIQUE(room_id,anchor),
    FOREIGN KEY(room_id,run_id) REFERENCES runs(room_id,id)
);
CREATE INDEX IF NOT EXISTS sending ON replies(state,changed);
CREATE TABLE IF NOT EXISTS audit(
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, tenant_id text, actor text NOT NULL,
    action text NOT NULL, subject text NOT NULL, created bigint NOT NULL
);

-- A grant never promotes messages that were received in preview or while paused.
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS live_after_seq bigint NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS live boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS activity_msg ON messages(received) WHERE kind='group';
CREATE INDEX IF NOT EXISTS activity_replies ON replies(room_id,created);
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS request_limit int NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS model_usage(
    tenant_id text NOT NULL REFERENCES tenants(id),
    utc_day bigint NOT NULL, requests int NOT NULL,
    PRIMARY KEY(tenant_id,utc_day)
);
