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

-- Connections are reusable within a tenant. Only Center decrypts secrets.
CREATE TABLE IF NOT EXISTS providers(
    id text PRIMARY KEY, tenant_id text NOT NULL REFERENCES tenants(id),
    name text NOT NULL, base_url text NOT NULL, secret text,
    model text NOT NULL, effort text NOT NULL DEFAULT 'auto', speed text NOT NULL DEFAULT 'auto',
    is_default boolean NOT NULL DEFAULT false, UNIQUE(tenant_id,id), UNIQUE(tenant_id,name)
);
CREATE UNIQUE INDEX IF NOT EXISTS tenant_default ON providers(tenant_id) WHERE is_default;

-- Migrate the original per-tenant key in place, without decrypting it or changing old model choices.
INSERT INTO providers(id,tenant_id,name,base_url,secret,model,is_default)
    SELECT id,id,'OpenAI','https://api.openai.com/v1',model_secret,'gpt-5.4',true
    FROM tenants WHERE model_secret IS NOT NULL;
UPDATE tenants SET model_secret=NULL WHERE model_secret IS NOT NULL;

ALTER TABLE profiles ADD COLUMN IF NOT EXISTS identity_text text NOT NULL DEFAULT '';
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS provider_id text;
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS effort text NOT NULL DEFAULT 'inherit';
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS speed text NOT NULL DEFAULT 'inherit';
DO $$ BEGIN
    ALTER TABLE profiles ADD CONSTRAINT profile_provider
        FOREIGN KEY(tenant_id,provider_id) REFERENCES providers(tenant_id,id);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS skills(
    id text PRIMARY KEY, tenant_id text NOT NULL REFERENCES tenants(id),
    name text NOT NULL, description text NOT NULL, content text NOT NULL,
    docs jsonb NOT NULL DEFAULT '{}', UNIQUE(tenant_id,id), UNIQUE(tenant_id,name)
);
CREATE TABLE IF NOT EXISTS profile_skills(
    tenant_id text NOT NULL, profile_id text NOT NULL, skill_id text NOT NULL,
    position smallint NOT NULL, PRIMARY KEY(profile_id,skill_id),
    FOREIGN KEY(tenant_id,profile_id) REFERENCES profiles(tenant_id,id) ON DELETE CASCADE,
    FOREIGN KEY(tenant_id,skill_id) REFERENCES skills(tenant_id,id)
);

ALTER TABLE rooms ADD COLUMN IF NOT EXISTS identity_text text NOT NULL DEFAULT '';
ALTER TABLE rooms ADD COLUMN IF NOT EXISTS remember boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS preferences(
    room_id text NOT NULL REFERENCES rooms(id), sender text NOT NULL,
    note text NOT NULL, source_seq bigint NOT NULL, changed bigint NOT NULL,
    PRIMARY KEY(room_id,sender)
);
ALTER TABLE replies ADD COLUMN IF NOT EXISTS reply_to bigint;
ALTER TABLE replies ADD COLUMN IF NOT EXISTS mention text;

-- The form assistant is a separate platform service. It has no room or tenant credentials.
CREATE TABLE IF NOT EXISTS system_model(
    id integer PRIMARY KEY CHECK(id=1), name text NOT NULL, base_url text NOT NULL,
    secret text NOT NULL, model text NOT NULL, speed text NOT NULL, effort text NOT NULL,
    enabled boolean NOT NULL, tenant_access boolean NOT NULL, request_limit integer NOT NULL,
    utc_day bigint NOT NULL DEFAULT 0, requests integer NOT NULL DEFAULT 0
);

-- Existing channels are WorkTool groups. Only a confirmed iLink binding creates a
-- private room. Its display name is never used as the protocol recipient.
ALTER TABLE channels ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'worktool'
    CHECK (kind IN ('worktool','ilink'));
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='rooms'::regclass
                   AND conname='rooms_supported_types') THEN
        ALTER TABLE rooms DROP CONSTRAINT IF EXISTS rooms_room_type_check;
        ALTER TABLE rooms ADD CONSTRAINT rooms_supported_types CHECK (room_type IN (1,2,3));
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS one_private_room ON rooms(channel_id) WHERE room_type=2;
CREATE TABLE IF NOT EXISTS ilink_accounts(
    channel_id text PRIMARY KEY REFERENCES channels(id),
    owner_hash text UNIQUE NOT NULL,
    credentials text, cursor_secret text, revision bigint NOT NULL DEFAULT 1,
    status text NOT NULL DEFAULT 'connecting'
        CHECK (status IN ('connecting','online','retrying','expired','disconnected')),
    last_sync bigint NOT NULL DEFAULT 0, live_from_ms bigint NOT NULL DEFAULT 0,
    error text NOT NULL DEFAULT '', send_error text NOT NULL DEFAULT '',
    CHECK ((credentials IS NULL) = (status IN ('expired','disconnected')))
);
-- Only the context of a live inbound message is eligible for a reply. Never
-- include these short-lived, encrypted tokens in history, prompts or snapshots.
CREATE TABLE IF NOT EXISTS ilink_contexts(
    seq bigint PRIMARY KEY REFERENCES messages(seq) ON DELETE CASCADE,
    secret text NOT NULL, expires bigint NOT NULL
);
CREATE INDEX IF NOT EXISTS ilink_context_expiry ON ilink_contexts(expires);
CREATE INDEX IF NOT EXISTS activity_direct ON messages(received) WHERE kind='direct';
