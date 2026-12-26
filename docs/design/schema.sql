-- Code Migrator: database design (PostgreSQL 17 + pgvector). Design reference;
-- development will turn this into versioned migrations.
-- cm_api:    web backend. cm_worker: background worker. Neither owns the tables,
--            so row-level security applies to both.
-- Columns ending in _on hold the date and time, with time zone.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE ROLE cm_api NOLOGIN;
CREATE ROLE cm_worker NOLOGIN;

-- ---------- accounts (read before we know who the user is, so no RLS) ----------
CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email         text NOT NULL,
  password_hash text NOT NULL,                       -- Argon2id
  created_on    timestamptz NOT NULL DEFAULT now(),
  updated_on    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX users_email_key ON users (lower(email));

CREATE TABLE sessions (
  token_hash bytea PRIMARY KEY,                      -- SHA-256 of the cookie value
  user_id    uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  created_on timestamptz NOT NULL DEFAULT now(),
  expires_on timestamptz NOT NULL
);

-- ---------- credentials ----------
CREATE TABLE connections (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  kind         text NOT NULL CHECK (kind IN ('git','ai')),
  provider     text NOT NULL,                        -- free text: github, gitlab, anthropic, openai, custom, ...
  label        text NOT NULL,
  base_url     text,                                 -- self-hosted GitLab or a custom AI service
  default_model text,                                -- AI only
  input_usd_per_mtok  numeric(10,4) CHECK (input_usd_per_mtok >= 0),   -- custom AI: entered by
  output_usd_per_mtok numeric(10,4) CHECK (output_usd_per_mtok >= 0),  -- the user, 0 if local
  last_four    text NOT NULL CHECK (length(last_four) <= 4),
  ciphertext   bytea,                                -- AES-256-GCM
  nonce        bytea,
  wrapped_key  bytea,                                -- data key, encrypted by the master key
  key_version  int NOT NULL DEFAULT 1,
  verified_on  timestamptz,
  removed_on   timestamptz,                          -- removing wipes the secret, keeps history
  status       text GENERATED ALWAYS AS
               (CASE WHEN removed_on IS NULL THEN 'active' ELSE 'removed' END) STORED,
  created_on   timestamptz NOT NULL DEFAULT now(),
  updated_on   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, user_id),
  -- without a price we could not enforce the spending limit
  CHECK (NOT (kind = 'ai' AND provider = 'custom') OR
         num_nulls(base_url, default_model, input_usd_per_mtok, output_usd_per_mtok) = 0),
  CHECK (CASE WHEN removed_on IS NULL THEN num_nulls(ciphertext, nonce, wrapped_key) = 0
              ELSE num_nonnulls(ciphertext, nonce, wrapped_key) = 0 END)
);

-- ---------- migrations ----------
CREATE TABLE migrations (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  source_git_id    uuid NOT NULL,
  target_git_id    uuid,
  ai_id            uuid NOT NULL,
  source_repo      text NOT NULL,
  source_branch    text NOT NULL,
  source_commit    text,                             -- pinned when cloned
  source_pack      text,                             -- free text: languages are not an enum
  target_pack      text NOT NULL,
  target_format    text NOT NULL CHECK (target_format IN ('web','api','mobile')),
  confidence       text NOT NULL DEFAULT 'experimental'
                   CHECK (confidence IN ('verified','experimental')),
  model            text NOT NULL,
  spend_limit_usd  numeric(10,4) NOT NULL DEFAULT 20 CHECK (spend_limit_usd > 0),
  rights_confirmed_on timestamptz NOT NULL,
  idempotency_key  uuid NOT NULL DEFAULT gen_random_uuid(),   -- a double click starts one migration
  status           text NOT NULL DEFAULT 'queued' CHECK (status IN (
                     'queued','analysing','awaiting_plan_approval','translating','comparing',
                     'awaiting_push_approval','pushing','completed',
                     'paused_spend_limit','rejected','failed','cancelled')),
  outcome          text CHECK (outcome IN ('full','partial')),
  target_repo      text,
  target_commit    text,
  error            text,
  created_on       timestamptz NOT NULL DEFAULT now(),
  updated_on       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, user_id),
  UNIQUE (user_id, idempotency_key),
  CHECK (status <> 'completed' OR outcome IS NOT NULL),
  -- a migration can only use its own user's credentials
  FOREIGN KEY (source_git_id, user_id) REFERENCES connections (id, user_id),
  FOREIGN KEY (target_git_id, user_id) REFERENCES connections (id, user_id),
  FOREIGN KEY (ai_id,         user_id) REFERENCES connections (id, user_id)
);
CREATE INDEX migrations_user_idx ON migrations (user_id, created_on DESC);

-- Job queue. One row per piece of work; a lost worker's lease expires and the job is retried.
CREATE TABLE jobs (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  kind         text NOT NULL CHECK (kind IN ('start','resume','push')),
  state        text NOT NULL DEFAULT 'ready' CHECK (state IN ('ready','leased','done','dead')),
  attempts     int NOT NULL DEFAULT 0,
  leased_until timestamptz,
  created_on   timestamptz NOT NULL DEFAULT now(),
  updated_on   timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);
CREATE INDEX jobs_ready_idx ON jobs (id) WHERE state IN ('ready','leased');
CREATE UNIQUE INDEX jobs_one_active_idx ON jobs (migration_id) WHERE state IN ('ready','leased');

-- ---------- code map and retrieval ----------
CREATE TABLE source_files (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  path         text NOT NULL,
  language     text,
  line_count   int NOT NULL,
  content      text NOT NULL,
  UNIQUE (migration_id, path),
  UNIQUE (id, migration_id, user_id),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);

CREATE TABLE symbols (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  file_id      uuid NOT NULL,
  kind         text NOT NULL,                        -- function, class, route, model, screen
  name         text NOT NULL,
  start_line   int NOT NULL,
  end_line     int NOT NULL CHECK (end_line >= start_line),
  code         text NOT NULL,
  embedding    vector(384),
  search       tsvector GENERATED ALWAYS AS (to_tsvector('simple', name || ' ' || code)) STORED,
  UNIQUE (id, migration_id, user_id),
  FOREIGN KEY (file_id, migration_id, user_id)
    REFERENCES source_files (id, migration_id, user_id) ON DELETE CASCADE
);
CREATE INDEX symbols_migration_idx ON symbols (migration_id);
CREATE INDEX symbols_search_idx ON symbols USING gin (search);
-- No vector index: a search covers one migration (a few hundred rows), so an exact scan is
-- both fast and more accurate.

CREATE TABLE symbol_edges (
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  from_id      uuid NOT NULL,
  to_id        uuid NOT NULL,
  kind         text NOT NULL CHECK (kind IN ('calls','imports','inherits','uses_model')),
  PRIMARY KEY (from_id, to_id, kind),
  FOREIGN KEY (from_id, migration_id, user_id) REFERENCES symbols (id, migration_id, user_id) ON DELETE CASCADE,
  FOREIGN KEY (to_id,   migration_id, user_id) REFERENCES symbols (id, migration_id, user_id) ON DELETE CASCADE
);
CREATE INDEX symbol_edges_to_idx ON symbol_edges (to_id);

-- Framework docs: public text shared by all users.
CREATE TABLE doc_chunks (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  pack       text NOT NULL,
  version    text NOT NULL,
  source_url text NOT NULL,
  body       text NOT NULL,
  embedding  vector(384) NOT NULL,
  search     tsvector GENERATED ALWAYS AS (to_tsvector('english', body)) STORED
);
CREATE INDEX doc_chunks_pack_idx ON doc_chunks (pack, version);
CREATE INDEX doc_chunks_search_idx ON doc_chunks USING gin (search);
CREATE INDEX doc_chunks_vec_idx ON doc_chunks USING hnsw (embedding vector_cosine_ops);

-- ---------- plan and approvals ----------
CREATE TABLE plans (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  version      int NOT NULL,
  body         jsonb NOT NULL,                       -- library mapping, risks, unsupported items
  cost_low_usd  numeric(10,4) NOT NULL,
  cost_high_usd numeric(10,4) NOT NULL CHECK (cost_high_usd >= cost_low_usd),
  created_on   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (migration_id, version),
  UNIQUE (id, migration_id, user_id),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);

CREATE TABLE modules (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  plan_id      uuid NOT NULL,
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  position     int NOT NULL,
  name         text NOT NULL,
  source_paths text[] NOT NULL,
  target_paths text[] NOT NULL,
  status       text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','translating','built','needs_attention')),
  repair_count int NOT NULL DEFAULT 0,
  created_on   timestamptz NOT NULL DEFAULT now(),
  updated_on   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (plan_id, position),
  FOREIGN KEY (plan_id, migration_id, user_id) REFERENCES plans (id, migration_id, user_id) ON DELETE CASCADE
);

-- One row per request for the user's decision. The worker creates it as 'pending'; the user's
-- answer fills it in once. It is tied to the exact thing the user saw.
CREATE TABLE approvals (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  gate         text NOT NULL CHECK (gate IN ('plan','push','spend_limit')),
  status       text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','approved','changes_requested','rejected','cancelled')),
  subject_hash bytea NOT NULL,
  comment      text,
  created_on   timestamptz NOT NULL DEFAULT now(),   -- when we asked
  decided_on   timestamptz,                          -- when the user answered
  CHECK ((status = 'pending') = (decided_on IS NULL)),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);
CREATE INDEX approvals_user_idx ON approvals (user_id, created_on DESC);
CREATE INDEX approvals_migration_idx ON approvals (migration_id);
CREATE UNIQUE INDEX approvals_one_pending_idx ON approvals (migration_id) WHERE status = 'pending';

CREATE FUNCTION decide_once() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status <> 'pending' THEN RAISE EXCEPTION 'approval already decided'; END IF;
  IF NEW.status <> 'pending' THEN NEW.decided_on := now(); END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER decide_once BEFORE UPDATE ON approvals FOR EACH ROW EXECUTE FUNCTION decide_once();

-- ---------- results ----------
CREATE TABLE target_files (
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  path         text NOT NULL,
  revision     int NOT NULL,
  content      text NOT NULL,
  created_on   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (migration_id, path, revision),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);

CREATE TABLE checks (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  name         text NOT NULL,
  held_out     boolean NOT NULL DEFAULT false,       -- never shown to the repair step
  request      jsonb NOT NULL,
  expected     jsonb,                                -- recorded from the original app
  actual       jsonb,
  result       text NOT NULL DEFAULT 'not_tested'
               CHECK (result IN ('match','differs','not_tested')),
  reason       text,
  created_on   timestamptz NOT NULL DEFAULT now(),
  updated_on   timestamptz NOT NULL DEFAULT now(),
  CHECK (result = 'not_tested' OR (expected IS NOT NULL AND actual IS NOT NULL)),
  UNIQUE (migration_id, name),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);

-- ---------- history and cost ----------
CREATE TABLE events (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,   -- also the live-stream cursor
  migration_id uuid NOT NULL,
  user_id      uuid NOT NULL,
  kind         text NOT NULL,
  message      text NOT NULL,
  data         jsonb NOT NULL DEFAULT '{}',
  created_on   timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);
CREATE INDEX events_stream_idx ON events (migration_id, id);

CREATE TABLE ai_calls (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  migration_id   uuid NOT NULL,
  user_id        uuid NOT NULL,
  step           text NOT NULL,
  model          text NOT NULL,
  input_tokens   int NOT NULL DEFAULT 0,
  cached_tokens  int NOT NULL DEFAULT 0,
  output_tokens  int NOT NULL DEFAULT 0,
  reserved_usd   numeric(10,4) NOT NULL,             -- worst case, counted until the call ends
  cost_usd       numeric(10,4),
  latency_ms     int,
  stop_reason    text,
  created_on     timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (migration_id, user_id) REFERENCES migrations (id, user_id) ON DELETE CASCADE
);
CREATE INDEX ai_calls_migration_idx ON ai_calls (migration_id);

-- Reserve the worst-case cost before an AI call. Returns NULL if it would pass the limit.
-- The row lock makes parallel calls wait, so together they can't overspend.
CREATE FUNCTION reserve_ai_call(p_migration uuid, p_step text, p_model text, p_max_usd numeric)
RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE lim numeric; owner_id uuid; used numeric; new_id bigint;
BEGIN
  SELECT spend_limit_usd, user_id INTO lim, owner_id FROM migrations WHERE id = p_migration FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'migration not found'; END IF;
  SELECT coalesce(sum(coalesce(cost_usd, reserved_usd)), 0) INTO used
    FROM ai_calls WHERE migration_id = p_migration;
  IF used + p_max_usd > lim THEN RETURN NULL; END IF;
  INSERT INTO ai_calls (migration_id, user_id, step, model, reserved_usd)
  VALUES (p_migration, owner_id, p_step, p_model, p_max_usd) RETURNING id INTO new_id;
  RETURN new_id;
END $$;

-- Published quality per combination; this is what earns the "verified" label.
CREATE TABLE route_results (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_pack  text NOT NULL,
  target_pack  text NOT NULL,
  model        text NOT NULL,
  repos_total  int NOT NULL CHECK (repos_total > 0),
  repos_built  int NOT NULL,
  checks_total int NOT NULL,
  checks_match int NOT NULL,
  ran_on       timestamptz NOT NULL DEFAULT now(),
  CHECK (repos_built BETWEEN 0 AND repos_total),
  CHECK (checks_match BETWEEN 0 AND checks_total)
);

-- ---------- audit and dashboard ----------
-- Who did what, when, and how the status changed. Triggers write it in the same transaction as the
-- change, so our code can't forget to. The app's roles can only read it.
-- No comments, repo names, emails or keys are copied here: only ids and statuses.
CREATE TABLE audit_log (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id      uuid REFERENCES users ON DELETE SET NULL,  -- account deleted: entry stays, unnamed
  actor        text NOT NULL CHECK (actor IN ('user','worker','system')),
  action       text NOT NULL,                        -- for example approval.rejected
  entity       text NOT NULL,                        -- table name
  entity_id    uuid,
  migration_id uuid,                                 -- plain id: the entry outlives the migration
  old_status   text,
  new_status   text,
  details      jsonb NOT NULL DEFAULT '{}',
  created_on   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_user_idx ON audit_log (user_id, created_on DESC);
CREATE INDEX audit_migration_idx ON audit_log (migration_id);

CREATE FUNCTION write_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  o jsonb := CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END;
  n jsonb := CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END;
  r jsonb := coalesce(n, o);
  one text := rtrim(TG_TABLE_NAME, 's');             -- migrations -> migration
  -- the database role that made the change, whether it logged in directly or used SET ROLE
  db_role text := coalesce(nullif(current_setting('role', true), 'none'), session_user);
  owner_id uuid := CASE WHEN TG_TABLE_NAME = 'users' THEN r->>'id' ELSE r->>'user_id' END;
  act text; info jsonb := '{}';
BEGIN
  IF TG_TABLE_NAME = 'users' THEN
    act := CASE TG_OP WHEN 'INSERT' THEN 'user.registered' WHEN 'DELETE' THEN 'user.deleted'
                      ELSE 'user.password_changed' END;
    IF TG_OP = 'DELETE' THEN owner_id := NULL; END IF;
  ELSE
    -- deleting an account also deletes its rows; user.deleted already records that
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = owner_id) THEN RETURN NULL; END IF;
    IF TG_TABLE_NAME = 'sessions' THEN
      IF TG_OP = 'DELETE' AND OLD.expires_on <= now() THEN RETURN NULL; END IF;   -- cleanup
      act := CASE TG_OP WHEN 'INSERT' THEN 'user.logged_in' ELSE 'user.logged_out' END;
    ELSIF TG_OP = 'DELETE' THEN
      IF TG_TABLE_NAME = 'approvals' THEN RETURN NULL; END IF;   -- deleted with its migration
      act := one || '.deleted';
    ELSIF TG_OP = 'INSERT' THEN
      act := one || CASE TG_TABLE_NAME WHEN 'approvals' THEN '.requested' ELSE '.created' END;
    ELSIF o->>'status' IS DISTINCT FROM n->>'status' THEN
      act := one || CASE TG_TABLE_NAME WHEN 'migrations' THEN '.status_changed'
                                       ELSE '.' || (n->>'status') END;
    ELSIF o->'spend_limit_usd' IS DISTINCT FROM n->'spend_limit_usd' THEN
      act := 'migration.spend_limit_changed';
      info := jsonb_build_object('from', o->'spend_limit_usd', 'to', n->'spend_limit_usd');
    ELSE
      RETURN NULL;                                   -- nothing worth recording
    END IF;
    IF TG_TABLE_NAME = 'approvals' THEN info := jsonb_build_object('gate', r->'gate'); END IF;
  END IF;
  INSERT INTO audit_log (user_id, actor, action, entity, entity_id, migration_id, old_status, new_status, details)
  VALUES (owner_id,
          CASE db_role WHEN 'cm_api' THEN 'user' WHEN 'cm_worker' THEN 'worker' ELSE 'system' END,
          act, TG_TABLE_NAME, (r->>'id')::uuid,
          CASE TG_TABLE_NAME WHEN 'migrations' THEN r->>'id' ELSE r->>'migration_id' END::uuid,
          o->>'status', n->>'status', info);
  RETURN NULL;
END $$;
CREATE TRIGGER audit AFTER INSERT OR DELETE OR UPDATE OF password_hash ON users
  FOR EACH ROW EXECUTE FUNCTION write_audit();
CREATE TRIGGER audit AFTER INSERT OR DELETE ON sessions FOR EACH ROW EXECUTE FUNCTION write_audit();
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['connections','migrations','approvals'] LOOP
    EXECUTE format('CREATE TRIGGER audit AFTER INSERT OR UPDATE OR DELETE ON %I
                    FOR EACH ROW EXECUTE FUNCTION write_audit()', t);
  END LOOP;
END $$;

-- updated_on is set by the database, not by our code
CREATE FUNCTION touch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_on := now(); RETURN NEW; END $$;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['users','connections','migrations','jobs','modules','checks'] LOOP
    EXECUTE format('CREATE TRIGGER touch BEFORE UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION touch()', t);
  END LOOP;
END $$;

-- One row per migration; the API filters it by date and adds it up for the dashboard.
-- security_invoker keeps row-level security working through the view.
CREATE VIEW migration_dashboard WITH (security_invoker = true) AS
SELECT m.id, m.user_id, m.source_repo, m.source_pack, m.target_pack, m.target_format, m.confidence,
       m.status, m.outcome, m.created_on, m.updated_on,
       a.plan_decision, a.push_decision, a.waiting_since,
       coalesce(c.matched, 0) AS checks_matched, coalesce(c.total, 0) AS checks_total,
       coalesce(x.cost_usd, 0) AS cost_usd
FROM migrations m
LEFT JOIN LATERAL (
  SELECT (array_agg(status ORDER BY created_on DESC) FILTER (WHERE gate = 'plan'))[1] AS plan_decision,
         (array_agg(status ORDER BY created_on DESC) FILTER (WHERE gate = 'push'))[1] AS push_decision,
         max(created_on) FILTER (WHERE status = 'pending') AS waiting_since
    FROM approvals WHERE migration_id = m.id) a ON true
LEFT JOIN LATERAL (
  SELECT count(*) FILTER (WHERE result = 'match') AS matched, count(*) AS total
    FROM checks WHERE migration_id = m.id) c ON true
LEFT JOIN LATERAL (SELECT sum(cost_usd) AS cost_usd FROM ai_calls WHERE migration_id = m.id) x ON true;

-- ---------- row-level security ----------
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['connections','migrations','jobs','source_files','symbols','symbol_edges',
    'plans','modules','approvals','target_files','checks','events','ai_calls',
    'audit_log'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY own_rows ON %I
      USING      (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
      WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- The worker must find work before it knows the user, so claiming goes through one function.
CREATE FUNCTION claim_job(lease interval DEFAULT '2 minutes', max_attempts int DEFAULT 3)
RETURNS TABLE (job_id bigint, migration_id uuid, user_id uuid, kind text, attempt int)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  UPDATE jobs j SET state = 'dead'
   WHERE j.state = 'leased' AND j.leased_until < now() AND j.attempts >= max_attempts;
  RETURN QUERY
  UPDATE jobs j SET state = 'leased', attempts = j.attempts + 1, leased_until = now() + lease
   WHERE j.id = (SELECT q.id FROM jobs q
                  WHERE q.state = 'ready' OR (q.state = 'leased' AND q.leased_until < now())
                  ORDER BY q.id FOR UPDATE SKIP LOCKED LIMIT 1)
  RETURNING j.id, j.migration_id, j.user_id, j.kind, j.attempts;
END $$;
REVOKE ALL ON FUNCTION claim_job(interval, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION claim_job(interval, int) TO cm_worker;

GRANT USAGE ON SCHEMA public TO cm_api, cm_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON users, sessions, connections, migrations TO cm_api;
GRANT SELECT, INSERT ON jobs TO cm_api;
-- only the worker can ask, only the user can answer
GRANT SELECT, UPDATE (status, comment) ON approvals TO cm_api;
GRANT INSERT (migration_id, user_id, gate, subject_hash) ON approvals TO cm_worker;
GRANT SELECT ON audit_log, migration_dashboard TO cm_api;
GRANT SELECT ON source_files, symbols, symbol_edges, plans, modules, target_files, checks,
                events, ai_calls, route_results TO cm_api;
GRANT SELECT ON connections, approvals TO cm_worker;
GRANT SELECT, UPDATE ON migrations, jobs TO cm_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON source_files, symbols, symbol_edges, plans, modules,
                target_files, checks, ai_calls TO cm_worker;
GRANT SELECT, INSERT ON events TO cm_worker;
GRANT SELECT ON doc_chunks TO cm_worker;
