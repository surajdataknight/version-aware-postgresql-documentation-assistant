# Version-aware PostgreSQL manual search

Find a backup option for a specific PostgreSQL patch and reopen the passage in its frozen manual. A major such as `16` resolves to the highest indexed patch of that major. An explicit patch such as `16.8` must be installed.

The importer checks the official release archive against the digest in `cmd/pgimport/releases.json`. It reads the bundled HTML when present. For releases such as 17.4 it configures the source tree and runs the PostgreSQL documentation build. Snapshots retain scoped HTML, a manifest and ordered blocks. A citation identifies the snapshot, page and block. Opening it checks the page digest and reads the corresponding nodes from the retained HTML.

## Setup on Linux or WSL2

Use Go 1.22+, Python 3.10+, PostgreSQL with the pgvector extension available, and a local database in which you can create the schema. Run commands from the checkout root. The examples keep archives, snapshots and traces in a sibling data directory.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
go build -buildvcs=false -o .venv/bin/pgimport ./cmd/pgimport

# Debian/Ubuntu helper installs missing documentation tools and imports both releases.
bash scripts/import-wsl.sh 16.8 17.4
python -m pgmanual --data ../pgdoc-data snapshots
```

To import an individual release with the build prerequisites already installed, run `pgimport -release 16.8 -data ../pgdoc-data`. Supply `-index keyword` or `-index hybrid` to migrate the configured database and publish the index in the same command. The archive cache is checked on every import. Rendering the same archive with different tool versions can produce a different snapshot ID. Keep the data directory to preserve its citations.

## Index and query

Create a dedicated database, for example with `createdb pgmanual` using your existing PostgreSQL login. Use `PGDOC_DSN` to override the default connection `dbname=pgmanual`. Standard libpq connection variables and a password file also work.

```sh
python -m pgmanual --data ../pgdoc-data migrate
python -m pgmanual --data ../pgdoc-data index <snapshot-id>
python -m pgmanual --data ../pgdoc-data coverage
python -m pgmanual --data ../pgdoc-data search 16 'pg_basebackup --checkpoint' --role client
python -m pgmanual --data ../pgdoc-data open '<pgdoc://citation-from-search>'
python -m pgmanual --data ../pgdoc-data trace <trace-id>
```

Index each snapshot once. The search combines exact command-qualified identifiers and PostgreSQL full-text ranks. Each route filters by build and role before ranking. The trace records which routes selected a passage. Publication changes the active pointer after validating the completed index. Builds stage one page per transaction. A session lock serializes imports for the same major. Readers resolve all requested builds once. An old snapshot can still be opened directly after another build becomes active.

On the pinned manuals, a client search for `pg_basebackup -i` returns the option requiring the reference backup manifest in 17.4 and no matching definition in 16.8. A bare command and flag restricts results to entries with that exact option. A longer question can also retrieve related passages, such as the server's WAL summary requirements. In 16.8, `pg_basebackup --checkpoint` returns both checkpoint aliases and the default mode. The `open` command also works offline without a database or model. Local traces contain the search question and retrieved excerpts.

## Windows

Run from the checkout in PowerShell. Go and Python must be on PATH. Set up the Python environment with `py -3 -m venv .venv` and `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`. The importer can use that interpreter directly.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\download-sources.ps1
go run -buildvcs=false ./cmd/pgimport -release 16.8 -data ../pgdoc-data -python .\.venv\Scripts\python.exe
powershell -ExecutionPolicy Bypass -File .\scripts\import-wsl.ps1
.\.venv\Scripts\python.exe -m pgmanual --data ../pgdoc-data snapshots
```

After installing the model dependencies below, one PowerShell command prepares the two baseline manuals, the 17.5 update, and both pinned models. It verifies existing snapshots and reuses the archive cache. Run subsequent model commands with the same Python environment and Hugging Face cache. If the model dependencies are in a virtual environment, pass its interpreter with `-Python`.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\prepare-offline.ps1
```

The WSL helper targets x86-64 Debian/Ubuntu. It cross-compiles the Go importer on Windows and runs it under WSL with the same archive and snapshot directories. The native 16.8 import and lexical query were exercised on Windows with Python 3.11 and PostgreSQL 17.11.

## CPU embeddings and local answers

Install the CPU build of PyTorch and the model dependencies, then download the two pinned model revisions. These steps require network access. Retrieval and generation use local files after download. Use one embedding or generation job at a time on a 16 GB host. The Windows CPU environment has an additional dependency constraint file. Pass `-c constraints-windows-cpu.txt` to the model installation command on Windows.

```sh
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.14.0
python -m pip install -r requirements-models.txt
python -m pgmanual --data ../pgdoc-data download-models embedding
python -m pgmanual --data ../pgdoc-data download-models generator
python -m pgmanual --data ../pgdoc-data index <snapshot-id> --embeddings
# Use the GGUF path printed by download-models generator.
llama-server -m <gguf-path> -c 4096 -np 1 --host 127.0.0.1 --port 8080 --jinja \
    --reasoning off -ngl all --load-mode none --no-host -b 256 -ub 128 --no-warmup
```

The server flags above were exercised with llama.cpp build 12823 (commit `3ab385146`) and an RTX 3060. The encoder is BGE-small-en-v1.5 (MIT), revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`. It uses normalized CLS vectors, CPU batches of eight, and the model tokenizer on the final heading-plus-passage input. The generator is Qwen3-4B Q4_K_M (Apache-2.0), revision `bc640142c66e1fdd12af0bd68f40445458f3869b`. Its download is verified against the GGUF SHA-256. The local server must implement `/apply-template`, `/tokenize` and `/completion`. [BGE model card](https://huggingface.co/BAAI/bge-small-en-v1.5) · [Qwen GGUF model card](https://huggingface.co/Qwen/Qwen3-4B-GGUF) · [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)

```sh
python -m pgmanual --data ../pgdoc-data ask 17 'Which manifest does pg_basebackup -i require?'
python -m pgmanual --data ../pgdoc-data compare 16 17 'When was incremental base backup introduced?'
python -m pgmanual --data ../pgdoc-data compare 17.5 16.8 'Which server versions support pg_basebackup --incremental?' --role client --other-role server
python -m pgmanual --data ../pgdoc-data search 16 'pg_basebackup --checkpoint' --mode keyword
```

The mixed-role example requires the 17.5 update. Its client manual says that incremental backup requires server version 17 or later. The corresponding paragraph in 17.4 discusses WAL streaming and tar format only. Each result links to the wording in its own snapshot.

Hybrid search fuses exact identifiers, full-text results and exact pgvector cosine search. Cache keys include the serialized text, model revision, pooling, normalization and inference library versions. Comparisons reserve a token allowance for each selected side. Each answer prints release- and role-labeled quotes. The prompt includes the requested releases and roles. In comparisons each evidence ID also carries its release and role, so similar passages from two manuals remain distinguishable. Explicit command names and acronyms in mixed-case questions must occur in the retrieved excerpts or their command labels. Validation checks literal text and evidence identifiers against the final context. A malformed or invalid response gets one retry with a stricter JSON schema. A missing side is reported explicitly. The trace retains the candidate list, packed text, token count, timings and validation status. Human review is still needed to judge whether the selected quotation answers the question.

## Evaluation and resource checks

```sh
python -m pgmanual --data ../pgdoc-data evaluate --answers --modes keyword dense hybrid
```

Pass `--answers` to generate answers and report which reviewed facts occur in the final cited quotes. Candidate recall uses the selected character spans, and packed recall uses the text actually sent to the model. Evaluation uses the same retrieval and packing functions as answers. Two reviewed questions check the checkpoint default and the client manifest plus WAL summary requirements. The report counts forbidden-release hits, invalid citations and which required source spans reached the final prompt. Run with the local generator available to measure packed-context recall. For the flat-window comparison, reindex the same snapshot with `index <snapshot-id> --embeddings --flat`, rerun the evaluation, then select the structure-aware build by running `index <snapshot-id> --embeddings` again.

With the pinned BGE encoder and Qwen generator, each reviewed question has two required source spans. The table counts spans present in the final model input. Both structure-aware hybrid answers also quoted all required facts. The six structure-aware retrieval runs produced zero wrong-release hits and zero invalid citations.

| Question | Structure-aware keyword | Structure-aware dense | Structure-aware hybrid | Flat hybrid |
| --- | ---: | ---: | ---: | ---: |
| 16.8 checkpoint option and default | 2/2 | 2/2 | 2/2 | 2/2 |
| 17.4 reference manifest and WAL summary interval | 2/2 | 1/2 | 2/2 | 1/2 |

On the Windows host, `python scripts/measure.py -- <command and arguments>` samples physical RAM and dedicated NVIDIA memory for the entire machine, including WSL, at intervals of at least 250 ms. These runs used a 16 GB host with an RTX 3060 and a single 4,096-token llama.cpp slot.

| Offline workload | Baseline host RAM | Peak host RAM | Peak dedicated GPU |
| --- | ---: | ---: | ---: |
| BGE indexing, three releases | 13,087 MiB | 13,820 MiB | 1,294 MiB |
| 17.4 manifest and WAL question, including local server startup | 11,726 MiB | 12,827 MiB | 4,281 MiB |
| Retrieval evaluation, index selection and CLI queries, including local server startup | 13,064 MiB | 14,997 MiB | 4,289 MiB |

The single-question demo met the RAM and GPU targets. The longer evaluation exceeded the 14 GB host RAM target. Citation validation checks the release, role and literal text. In a mixed-version example the generator also selected a passage about backup placement that did not answer the compatibility question. Reviewing the relevance of each returned quote catches this failure.

## Tests

```sh
go test ./...
python -m unittest discover -s tests -v
```

Set `PGDOC_TEST_DSN` to an isolated PostgreSQL database with pgvector installed to run the integration test. The database tests create isolated schemas and clean them up. Its two small synthetic manuals deliberately give the same command different flags. The suite checks version isolation, missing patch handling, citation text, repeat indexing, interrupted publication with a second reader, and reuse of cached vectors with a synthetic encoder.

For an interruption check on real imported patches, set `PGDOC_TEST_DATA` to the snapshot directory's parent (the same value as `--data`), and set `PGDOC_TEST_OLD` and `PGDOC_TEST_NEW` to two snapshot IDs of the same major, older first. With `PGDOC_TEST_DSN` set, rerun the Python suite. The test interrupts staging after a committed page, checks the previous active patch from another connection, resumes, reopens the old citation and checks the warm replay. Set `PGDOC_TEST_EMBEDDINGS=1` to include pinned BGE vectors.

Manual text is copyright the PostgreSQL Global Development Group and distributed under the PostgreSQL License. The importer downloads upstream material separately. The tiny test documents are synthetic. [Official source archives](https://www.postgresql.org/ftp/source/) · [PostgreSQL License](https://www.postgresql.org/about/licence/) · [Documentation build instructions](https://www.postgresql.org/docs/17/docguide-build.html)
