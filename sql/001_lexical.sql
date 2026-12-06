CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS manual_snapshot (
    id text PRIMARY KEY,
    major integer NOT NULL,
    patch integer NOT NULL,
    manifest jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS manual_build (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    snapshot_id text NOT NULL REFERENCES manual_snapshot,
    pipeline text NOT NULL,
    UNIQUE (snapshot_id, pipeline)
);
CREATE TABLE IF NOT EXISTS manual_active (
    major integer NOT NULL,
    patch integer NOT NULL,
    build_id bigint NOT NULL REFERENCES manual_build,
    PRIMARY KEY (major, patch)
);
CREATE TABLE IF NOT EXISTS manual_evidence (
    build_id bigint NOT NULL REFERENCES manual_build,
    page text NOT NULL,
    ordinal integer NOT NULL,
    role text NOT NULL CHECK (role IN ('client', 'server', 'release')),
    command text NOT NULL,
    aliases text[] NOT NULL,
    headings text[] NOT NULL,
    body text NOT NULL,
    fts tsvector NOT NULL,
    PRIMARY KEY (build_id, page, ordinal)
);
CREATE INDEX IF NOT EXISTS manual_evidence_fts ON manual_evidence USING gin (fts);
CREATE INDEX IF NOT EXISTS manual_evidence_aliases ON manual_evidence USING gin (aliases);
CREATE TABLE IF NOT EXISTS manual_xref (
    build_id bigint NOT NULL,
    page text NOT NULL,
    ordinal integer NOT NULL,
    target text NOT NULL,
    PRIMARY KEY (build_id, page, ordinal, target),
    FOREIGN KEY (build_id, page, ordinal) REFERENCES manual_evidence
);
