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

Run from the checkout in PowerShell with Go 1.22+, x86-64 WSL2 Debian/Ubuntu, and 64-bit Python on PATH. The pinned Windows model environment requires Python 3.11 or later because NumPy 2.4.6 requires it. These commands use Python 3.11. For local answers, install PostgreSQL with pgvector available, create the dedicated database described above, and put the CUDA build of `llama-server` on PATH. See the tested llama.cpp build below.

```powershell
py -3.11 -m venv .venv
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip install -r requirements.txt
& $py -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.14.0
& $py -m pip install -c constraints-windows-cpu.txt -r requirements-models.txt
powershell -ExecutionPolicy Bypass -File ./scripts/prepare-offline.ps1 -Python $py
& $py -m pgmanual --data ../pgdoc-data snapshots
```

The preparation command downloads and verifies the three source releases and both pinned models. Use the same interpreter and Hugging Face cache for subsequent commands. Set `PGDOC_DSN` for the dedicated database if your connection differs from the default. In a fresh data directory the following selects the 17.4 snapshot and indexes it for the demo.

```powershell
$snap17 = ((& $py -m pgmanual --data ../pgdoc-data snapshots | Select-String '^17\.4 ' | Select-Object -First 1).Line -split ' ')[1]
& $py -m pgmanual --data ../pgdoc-data migrate
& $py -m pgmanual --data ../pgdoc-data index $snap17 --embeddings
```

In a second PowerShell window in the same checkout, start the local generator.

```powershell
$gguf = & ./.venv/Scripts/python.exe -m pgmanual --data ../pgdoc-data download-models generator
llama-server -m $gguf -c 4096 -np 1 --host 127.0.0.1 --port 8080 --jinja --reasoning off -ngl all --load-mode none --no-host -b 256 -ub 128 --no-warmup
```

Back in the first window, ask the question and reopen each citation printed with the answer.

```powershell
$answer = & $py -m pgmanual --data ../pgdoc-data ask 17.4 'For pg_basebackup -i what manifest do I supply and which LSNs must the WAL summaries cover?'
$answer
$answer | Where-Object { $_ -like 'pgdoc://*' } | ForEach-Object { & $py -m pgmanual --data ../pgdoc-data open $_ }
```

The 17.4 demo should cite the reference backup manifest in the client manual and the interval from the prior backup's start LSN through the current backup's start LSN in the server manual.

For a keyword-only installation, create the virtual environment and install `requirements.txt` as above. Then prepare the two baseline manuals and follow the index and query commands above.

```powershell
powershell -ExecutionPolicy Bypass -File ./scripts/download-sources.ps1
go run -buildvcs=false ./cmd/pgimport -release 16.8 -data ../pgdoc-data -python $py
powershell -ExecutionPolicy Bypass -File ./scripts/import-wsl.ps1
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

Hybrid search fuses exact identifiers, full-text results and exact pgvector cosine search. Cache keys include the serialized text, model revision, pooling, normalization and inference library versions. Comparisons reserve a token allowance for each selected side. Each answer prints release- and role-labeled quotes. The prompt includes the requested releases and roles. In comparisons each evidence ID also carries its release and role, so similar passages from two manuals remain distinguishable. Explicit command names and acronyms in mixed-case questions must occur in the retrieved excerpts or their command labels. Validation checks literal text and evidence identifiers against the final context. A malformed or invalid response gets one retry with a stricter JSON schema. A missing side is reported explicitly. The trace retains the candidate list, packed text, token count, timings and validation status. Before displaying a quote, the CLI asks the local model to extract the words that answer the question, checks that they occur verbatim, and asks it to grade that proposed answer against the question and quote. Recognized version-compatibility questions also require explicit version language in the supporting words. The trace records the accepted support spans. Queries with no accepted citations report insufficient evidence. A comparison or multi-part question can report partial evidence.

## Evaluation and resource checks

The benchmark runs four cases through the same retrieval, packing and answer functions as the CLI. They cover checkpoint mode, two prerequisites from different pages, and the same client compatibility question on 17.4 and 17.5. The 17.4 compatibility paragraph omits the incremental minimum. The 17.5 paragraph gives it explicitly. The expected outcomes for that pair are abstention and a supported answer, respectively.

Save one JSONL file per configuration. Score it offline using the same frozen manuals. The default cutoff is five candidates in the order offered to the packer.

```sh
python -m pgmanual --data ../pgdoc-data evaluate --answers --modes keyword dense hybrid > run.jsonl
python -m pgmanual --data ../pgdoc-data score run.jsonl --k 5
python -m pgmanual --data ../pgdoc-data score run.jsonl --review-template > reviews.jsonl
# Fill in reviewer and statements for each assessed quote.
python -m pgmanual --data ../pgdoc-data score run.jsonl --reviews reviews.jsonl
```

- **Ranking.** Required-fact Recall@k counts distinct required facts in the top k visible spans, accepting labeled alternate passages. Mean nDCG@k uses graded source-block judgments (2 for direct evidence, 1 for useful background, 0 otherwise), exponential gains, logarithmic discounts, and an ideal ranking over the full labeled pool. Repeated blocks earn gain once. Unjudged hits retain their rank and receive zero gain. Check the judged-hit fraction when comparing new retrievers and extend the pool when coverage drops. The benchmark labels are in `pgmanual/benchmark.py`.
- **Packed evidence and scope.** All-facts coverage requires every fact to survive the actual token budget on an answerable case. The scorecard independently reopens citations and reports the fraction of cases with a release, role or citation violation at retrieval, packing and display. An unavailable tokenizer or generator has an explicit status.
- **Independent answer review.** Each template row gives the question, quote, citation and acceptable source spans for each fact ID. Reopen the citation with `pgmanual open` using the same `--data` directory. Split the quote into its material factual statements. For each, record the claim, whether the citation supports it in context, whether it is correct as presented for this question and release, and the required fact IDs it actually conveys. Equivalent wording counts. A supported statement can cover zero required facts. For example, a statement entry for the manifest is `{"claim":"The reference backup manifest is required.","supported":true,"correct":true,"facts":["manifest"]}`. Use a reviewer independent of the answering model. The template omits retrieval mode and the model's own verdict. Leave `statements` null for pending review. Reviews match the exact case, citation, release, role and quote, so changed answers require fresh judgment.
- **Answer metrics.** Faithfulness counts supported statements out of reviewed statements. Completeness counts correctly supported required facts on assessed, answerable cases. A question passes complete-and-correct only with an answered status, all required facts, valid citations and every statement supported and correct. False completion is measured among assessed responses labeled answered. Unnecessary abstention is measured among fully answerable cases with an answer outcome. The unanswerable case and the version pair have separate results. Every rate includes its denominator. Check pending reviews and case statuses before comparing modes.
- **Latency.** Fresh answer runs measure wall time from retrieval through final answer validation, excluding model startup and benchmark scoring. The report includes nearest-rank p50 and p95 in milliseconds and the sample count. Four cases per mode are a smoke check. The local resource sampler below measures host-wide memory.

For the flat-window comparison, reindex the same snapshot with `index <snapshot-id> --embeddings --flat`, repeat the evaluation with the same cutoff and prompt budget, and restore the structured build with `index <snapshot-id> --embeddings`.

In the earlier two-question run with the pinned BGE encoder and Qwen generator, each question had two required source spans. The table counts spans present in the final model input. Both structure-aware hybrid answers also quoted all required facts. The six structure-aware retrieval runs produced zero wrong-release hits and zero invalid citations.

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

All measured workloads met the 15 GiB (15,360 MiB) host RAM target and the 10 GB dedicated GPU target. The longest evaluation peaked at 14,997 MiB of host RAM, leaving 363 MiB under the RAM target. Citation validation checks the release, role and literal text. The measurements above predate the extra citation-review calls. Replaying the mixed-version example with the pinned model rejected the backup-placement passage. The model can still misjudge relevance, and the review adds local inference time.

## Tests

```sh
go test ./...
python -m unittest discover -s tests -v
```

Set `PGDOC_TEST_LLAMA_PORT` to the port of the pinned local llama.cpp server to exercise the citation reviewer with compatibility, backup-location and manifest questions.

Set `PGDOC_TEST_DSN` to an isolated PostgreSQL database with pgvector installed to run the integration test. The database tests create isolated schemas and clean them up. Its two small synthetic manuals deliberately give the same command different flags. The suite checks version isolation, missing patch handling, citation text, repeat indexing, interrupted publication with a second reader, and reuse of cached vectors with a synthetic encoder.

For an interruption check on real imported patches, set `PGDOC_TEST_DATA` to the snapshot directory's parent (the same value as `--data`), and set `PGDOC_TEST_OLD` and `PGDOC_TEST_NEW` to two snapshot IDs of the same major, older first. With `PGDOC_TEST_DSN` set, rerun the Python suite. The test interrupts staging after a committed page, checks the previous active patch from another connection, resumes, reopens the old citation and checks the warm replay. Set `PGDOC_TEST_EMBEDDINGS=1` to include pinned BGE vectors.

Manual text is copyright the PostgreSQL Global Development Group and distributed under the PostgreSQL License. The importer downloads upstream material separately. The tiny test documents are synthetic. [Official source archives](https://www.postgresql.org/ftp/source/) · [PostgreSQL License](https://www.postgresql.org/about/licence/) · [Documentation build instructions](https://www.postgresql.org/docs/17/docguide-build.html)
