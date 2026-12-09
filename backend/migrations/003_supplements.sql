ALTER TABLE runs ADD COLUMN supplement_of uuid REFERENCES runs(id);
ALTER TABLE runs ADD COLUMN supplement_key text;
CREATE UNIQUE INDEX runs_supplement_key ON runs (supplement_key);

ALTER TABLE datasets ADD COLUMN internal boolean NOT NULL DEFAULT false;

CREATE TABLE supplements (
    id uuid PRIMARY KEY,
    base_run_id uuid NOT NULL REFERENCES runs(id),
    base_dataset_id uuid NOT NULL REFERENCES datasets(id),
    supplement_dataset_id uuid NOT NULL REFERENCES datasets(id),
    candidate_run_id uuid NOT NULL REFERENCES runs(id),
    superseded_by uuid REFERENCES supplements(id),
    submitted_by uuid NOT NULL REFERENCES users(id),
    request_key text,
    content_key text NOT NULL,
    returns jsonb NOT NULL CHECK (jsonb_typeof(returns) = 'array'),
    report jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (submitted_by, request_key),
    UNIQUE (base_run_id, content_key)
);
CREATE INDEX supplements_base ON supplements (base_run_id, created_at DESC);
CREATE INDEX supplements_candidate ON supplements (candidate_run_id);
