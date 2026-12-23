CREATE TABLE source (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code text NOT NULL, revision int NOT NULL DEFAULT 1,
  cohort int NOT NULL, course text NOT NULL DEFAULT '858',
  topic text NOT NULL, kind text NOT NULL, name text NOT NULL,
  body text NOT NULL, location text NOT NULL, media text,
  digest text NOT NULL, active boolean NOT NULL DEFAULT true,
  permitted text[] NOT NULL, attributes jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE(code,revision)
);
CREATE UNIQUE INDEX source_current ON source(code) WHERE active;
CREATE INDEX source_lookup ON source(course,cohort,topic) WHERE active;
CREATE TABLE chunk (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL REFERENCES source, seq int NOT NULL,
  body text NOT NULL, embedding public.vector(512), encoder text,
  UNIQUE(source_id,seq)
);
CREATE TABLE offering (
  code text NOT NULL, cohort int NOT NULL, name text NOT NULL,
  price_cents int NOT NULL CHECK (price_cents>=0), start_on date NOT NULL, end_on date NOT NULL,
  replay_days int NOT NULL, reviews int NOT NULL, support text NOT NULL, plan text NOT NULL,
  PRIMARY KEY (code,cohort,start_on), CHECK (start_on<end_on)
);
CREATE TABLE intake (
  batch text PRIMARY KEY, source_group text NOT NULL, source_version text NOT NULL,
  received timestamptz NOT NULL DEFAULT clock_timestamp(),
  original jsonb NOT NULL, normalized jsonb NOT NULL, summary jsonb NOT NULL
);
CREATE TABLE conversation_case (
  id text PRIMARY KEY, batch text NOT NULL REFERENCES intake,
  person text NOT NULL, dialogue jsonb NOT NULL, concern text NOT NULL,
  strategy text NOT NULL, assets text[] NOT NULL,
  outcome text NOT NULL CHECK(outcome IN ('won','lost','unknown')),
  stage text NOT NULL
);
CREATE TABLE project (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), topic text NOT NULL,
  headline text NOT NULL, audience text NOT NULL, aim text NOT NULL,
  evidence jsonb NOT NULL, author text NOT NULL REFERENCES account,
  revision int NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE work (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), project_id uuid NOT NULL REFERENCES project,
  channel text NOT NULL CHECK(channel IN ('wechat','zhihu','red','bili','douyin')),
  revision int NOT NULL DEFAULT 0, status text NOT NULL DEFAULT 'planned',
  published_revision int, published_at timestamptz, receipt text UNIQUE,
  views int NOT NULL DEFAULT 0 CHECK (views>=0),
  UNIQUE(project_id,channel)
);
CREATE TABLE edition (
  work_id uuid NOT NULL REFERENCES work, revision int NOT NULL, title text NOT NULL,
  body text NOT NULL, storyboard jsonb NOT NULL DEFAULT '[]',
  sources uuid[] NOT NULL, files jsonb NOT NULL DEFAULT '[]',
  author text NOT NULL REFERENCES account,
  digest text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY(work_id,revision)
);
ALTER TABLE work ADD CONSTRAINT published_version
  FOREIGN KEY (id,published_revision) REFERENCES edition(work_id,revision);
CREATE TABLE thread (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), person text NOT NULL, cohort int NOT NULL,
  channel text NOT NULL, work_id uuid REFERENCES work, latest int NOT NULL DEFAULT 0,
  facts jsonb NOT NULL DEFAULT '{}', opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE(person,cohort)
);
CREATE TABLE inbound (
  thread_id uuid NOT NULL REFERENCES thread, seq int NOT NULL, external_id text NOT NULL UNIQUE,
  at timestamptz NOT NULL, kind text NOT NULL CHECK(kind IN ('text','voice')),
  content text, clip text, PRIMARY KEY(thread_id,seq)
);
CREATE TABLE outbound (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), thread_id uuid NOT NULL,
  through int NOT NULL, at timestamptz NOT NULL, body text NOT NULL, facts jsonb NOT NULL,
  attachments jsonb NOT NULL, tools jsonb NOT NULL DEFAULT '[]', receipt text UNIQUE,
  UNIQUE(thread_id,through), FOREIGN KEY(thread_id,through) REFERENCES inbound(thread_id,seq)
);
CREATE TABLE booking (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), thread_id uuid NOT NULL REFERENCES thread,
  group_code text NOT NULL, cohort int NOT NULL, confirmed_at timestamptz,
  UNIQUE(thread_id,cohort)
);
CREATE TABLE payment (
  receipt text PRIMARY KEY, booking_id uuid NOT NULL REFERENCES booking,
  cents int NOT NULL CHECK(cents>0), refund_of text REFERENCES payment,
  verified_at timestamptz NOT NULL, verifier text NOT NULL REFERENCES account
);
CREATE TABLE roster (
  person text NOT NULL, cohort int NOT NULL, group_code text NOT NULL,
  registration text NOT NULL, active boolean NOT NULL, PRIMARY KEY(person,cohort)
);
CREATE TABLE event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  scope text NOT NULL, entity text NOT NULL, action text NOT NULL,
  at timestamptz NOT NULL DEFAULT clock_timestamp(), payload jsonb NOT NULL,
  business_key text UNIQUE
);
CREATE INDEX event_by_scope ON event(scope,entity,at);
CREATE TABLE question (
  id text PRIMARY KEY, family text NOT NULL, topic text NOT NULL, kind text NOT NULL,
  difficulty int NOT NULL CHECK(difficulty BETWEEN 1 AND 5),
  minutes int NOT NULL CHECK(minutes>0), points int NOT NULL CHECK(points>0),
  prompt text NOT NULL, rubric jsonb NOT NULL, answer jsonb NOT NULL,
  source_id uuid NOT NULL REFERENCES source, fingerprint text NOT NULL UNIQUE,
  attributes jsonb NOT NULL DEFAULT '{}', active boolean NOT NULL DEFAULT true
);
CREATE INDEX question_family ON question(topic, family, kind) WHERE active;
CREATE TABLE paper (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name text NOT NULL, blueprint jsonb NOT NULL,
  questions text[] NOT NULL, version int NOT NULL DEFAULT 1, roster text[] NOT NULL,
  formal boolean NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE submission (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), paper_id uuid NOT NULL REFERENCES paper,
  person text NOT NULL, round int NOT NULL DEFAULT 1, original jsonb NOT NULL, images jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(), state text NOT NULL DEFAULT 'submitted',
  version int NOT NULL DEFAULT 0, UNIQUE(paper_id,person,round)
);
CREATE TABLE grade (
  submission_id uuid NOT NULL REFERENCES submission, version int NOT NULL, decisions jsonb NOT NULL,
  points int NOT NULL CHECK(points>=0), signed_by text REFERENCES account,
  reason text NOT NULL, final boolean NOT NULL, issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY(submission_id,version)
);
CREATE TABLE practice (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), person text NOT NULL,
  submission_id uuid NOT NULL, version int NOT NULL, question_id text NOT NULL REFERENCES question,
  mistake text NOT NULL, diagnosis jsonb NOT NULL, followup_id text REFERENCES question,
  retest_id text REFERENCES question, state text NOT NULL DEFAULT 'diagnosed',
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  FOREIGN KEY(submission_id,version) REFERENCES grade,
  UNIQUE(submission_id,version,question_id)
);
CREATE TABLE attempt (
  practice_id uuid NOT NULL REFERENCES practice, seq int NOT NULL,
  phase text NOT NULL, question_id text NOT NULL REFERENCES question,
  draft text, hint int NOT NULL CHECK (hint>=0), message text NOT NULL,
  correct boolean, independent boolean NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(practice_id,seq)
);
CREATE TABLE memory (
  module text NOT NULL REFERENCES module, person text NOT NULL, key text NOT NULL,
  value jsonb NOT NULL, confirmed boolean NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(module,person,key)
);
CREATE TABLE report (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), kind text NOT NULL,
  cutoff timestamptz NOT NULL, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  digest text NOT NULL, data jsonb NOT NULL, UNIQUE(kind,cutoff,digest)
);
CREATE TABLE experiment (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), code text NOT NULL, variant text NOT NULL,
  input_version text NOT NULL, details jsonb NOT NULL, results jsonb NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
