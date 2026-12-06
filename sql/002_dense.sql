CREATE TABLE IF NOT EXISTS manual_embedding (
    key text PRIMARY KEY,
    fingerprint text NOT NULL,
    serialized text NOT NULL,
    embedding vector(384) NOT NULL
);
CREATE TABLE IF NOT EXISTS manual_span (
    build_id bigint NOT NULL,
    page text NOT NULL,
    ordinal integer NOT NULL,
    start_char integer NOT NULL,
    end_char integer NOT NULL CHECK (end_char > start_char),
    embedding_key text NOT NULL REFERENCES manual_embedding,
    PRIMARY KEY (build_id,page,ordinal,start_char),
    FOREIGN KEY (build_id,page,ordinal) REFERENCES manual_evidence
);
