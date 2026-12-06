CREATE TABLE IF NOT EXISTS manual_build_page (
    build_id bigint NOT NULL REFERENCES manual_build,
    page text NOT NULL,
    html_sha256 text NOT NULL,
    PRIMARY KEY (build_id,page)
);
CREATE TABLE IF NOT EXISTS manual_import (
    build_id bigint PRIMARY KEY REFERENCES manual_build,
    status text NOT NULL CHECK (status IN ('staging','published')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
