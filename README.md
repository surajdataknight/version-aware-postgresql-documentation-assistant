# Version-aware PostgreSQL manual search

Search the backup, restore, WAL, and release-note sections of the pinned PostgreSQL 16.8, 17.4, and 17.5 manuals. Query a major such as `16` to use its highest indexed patch, or enter an exact patch such as `16.8` to use that specific index. Every result includes a citation you can reopen against its original snapshot.

The importer verifies the official source archive against the SHA-256 digests in `cmd/pgimport/releases.json`. It uses bundled HTML when available and runs the PostgreSQL documentation build otherwise. A snapshot contains the selected HTML pages, a manifest, and ordered text blocks. A citation identifies the snapshot, page, and block.

## Setup on Linux or WSL2

Run commands from the repository root. These examples keep archives, snapshots, and traces in `../pgdoc-data`. The keyword workflow uses Go 1.22+ and Python 3.10+ with `venv` support (`python3-venv` on Debian/Ubuntu). Follow the database setup below before indexing.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt

# On Debian/Ubuntu, install missing build dependencies with sudo and import both snapshots.
bash scripts/import-wsl.sh 16.8 17.4
python -m pgmanual --data ../pgdoc-data snapshots
```

If you already have the required build tools, import a single release with `go run -buildvcs=false ./cmd/pgimport -release 16.8 -data ../pgdoc-data`. The helper and the direct command both create snapshots. To migrate and index in one invocation, add `-index keyword` or `-index hybrid` to the Go command. Hybrid indexing requires the embedding setup below.

The importer checks the archive cache on every import. Rendering with different tool versions can produce a different snapshot ID. Retain the data directory so existing citations can still be reopened.

## Index and query

Use a running PostgreSQL server with pgvector available, including for keyword search. Create a database such as `pgmanual` with `createdb pgmanual` using your existing PostgreSQL login, or have your database administrator create it. The indexing login needs permission to create the application tables in its target schema. If that login cannot create the `vector` extension, have an administrator install the `vector` extension in the database before running `migrate`. The default connection is `dbname=pgmanual`. Set `PGDOC_DSN` to override it. Standard libpq connection variables and password files also work.

Run `snapshots` and copy the second column for the 16.8 snapshot into `SNAPSHOT_ID`. Repeat the `index` command with the 17.4 snapshot ID if you want to search it too. `coverage` lists the published builds and their pages.

```sh
python -m pgmanual --data ../pgdoc-data migrate
python -m pgmanual --data ../pgdoc-data index SNAPSHOT_ID
python -m pgmanual --data ../pgdoc-data coverage
python -m pgmanual --data ../pgdoc-data search 16 'pg_basebackup --checkpoint' --role client --mode keyword
```

Copy a `pgdoc://` citation and the trace ID from the search output to inspect them.

```sh
python -m pgmanual --data ../pgdoc-data open 'CITATION'
python -m pgmanual --data ../pgdoc-data trace TRACE_ID
```

Keyword search ranks command-qualified identifiers and PostgreSQL full-text matches within the selected build and roles. A bare command and flag restricts results to entries for that exact option. For example, the 17.4 client manual documents the reference backup manifest for `pg_basebackup -i`, while the same search in 16.8 returns no eligible passages. The 16.8 search for `pg_basebackup --checkpoint` returns the available checkpoint modes and their default. Longer questions can retrieve related server passages, such as the WAL summary requirements.

Index builds stage one page per transaction under a lock for their major version. Rerunning the same build skips completed pages. A build becomes searchable for its patch after validation, and readers resolve the builds for a query together. `open` checks the retained page and re-extracts the cited text without a database or model. Local traces contain the question and retrieved excerpts.

## Windows

Run from the repository root in PowerShell with Go 1.22+, the Windows Python launcher (`py`), and an x86-64 Debian or Ubuntu distribution as your default WSL2 distribution. The commands use 64-bit Python 3.11, the version tested with the pinned Windows model dependencies. Before indexing, follow the database setup in [Index and query](#index-and-query). For the local-answer demo, put the tested CUDA build of `llama-server` on PATH as described below. For keyword search, use the keyword-only setup at the end of this section.

```powershell
py -3.11 -m venv .venv
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip install -r requirements.txt
& $py -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.14.0
& $py -m pip install -c constraints-windows-cpu.txt -r requirements-models.txt
powershell -ExecutionPolicy Bypass -File ./scripts/prepare-offline.ps1 -Python $py
& $py -m pgmanual --data ../pgdoc-data snapshots
```

The preparation script verifies all three source archives, prepares or verifies their snapshots, and downloads the pinned models into the Hugging Face cache. It uses WSL to import missing snapshots. Keep the same Python environment and Hugging Face cache for subsequent commands. In a fresh data directory, the following selects and indexes the 17.4 snapshot for the demo. If several snapshots are listed for 17.4, set `$snap17` to the ID you want to publish.

```powershell
$snap17 = ((& $py -m pgmanual --data ../pgdoc-data snapshots | Select-String '^17\.4 ' | Select-Object -First 1).Line -split ' ')[1]
& $py -m pgmanual --data ../pgdoc-data migrate
& $py -m pgmanual --data ../pgdoc-data index $snap17 --embeddings
```

In a second PowerShell window in the same checkout, start the local generator. Use the same `HF_HOME` if you set one during setup. `HF_HUB_OFFLINE=1` tells the Hub client to use the cached GGUF.

```powershell
$env:HF_HUB_OFFLINE = "1"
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

For keyword search, run the first three setup commands above through the installation of `requirements.txt`. Import the two baseline snapshots below, then use [Index and query](#index-and-query), replacing `python` with `& $py` in PowerShell.

```powershell
powershell -ExecutionPolicy Bypass -File ./scripts/download-sources.ps1
go run -buildvcs=false ./cmd/pgimport -release 16.8 -data ../pgdoc-data -python $py
powershell -ExecutionPolicy Bypass -File ./scripts/import-wsl.ps1
```

The WSL helper targets x86-64 Debian/Ubuntu. It cross-compiles the Go importer on Windows and runs it under WSL with the same archive and snapshot directories. The native 16.8 import and lexical query were exercised on Windows with Python 3.11 and PostgreSQL 17.11.

## CPU embeddings and local answers

On Linux or WSL2, use Python 3.11 for the model setup. Install into the virtual environment from setup. Put the CUDA build of `llama-server` on PATH. The commands below install CPU PyTorch, download the two pinned models, and start the generator. On Windows, use the installation commands and dependency constraints in [Windows](#windows). Once the caches are populated, embedding and generation use local model files. The example server uses CUDA for generation.

```sh
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.14.0
python -m pip install -r requirements-models.txt
python -m pgmanual --data ../pgdoc-data download-models embedding
gguf=$(python -m pgmanual --data ../pgdoc-data download-models generator)
llama-server -m "$gguf" -c 4096 -np 1 --host 127.0.0.1 --port 8080 --jinja \
    --reasoning off -ngl all --load-mode none --no-host -b 256 -ub 128 --no-warmup
```

The server flags above were exercised with llama.cpp build 12823 (commit `3ab385146`) and an RTX 3060. [llama.cpp release](https://github.com/ggml-org/llama.cpp/releases/tag/b12823) | [Server documentation at that commit](https://github.com/ggml-org/llama.cpp/blob/3ab385146/tools/server/README.md)

The encoder is BGE-small-en-v1.5 (MIT), revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`. It uses normalized CLS vectors, CPU batches of eight, and the model tokenizer on the final heading-plus-passage input. The generator is Qwen3-4B Q4_K_M (Apache-2.0), revision `bc640142c66e1fdd12af0bd68f40445458f3869b`. Its download is verified against the GGUF SHA-256. The local server must implement `/apply-template`, `/tokenize`, and `/completion`. The CLI connects to `127.0.0.1:8080` by default. Use `--port` with `ask`, `compare`, or `evaluate` if you start the server on another port. [BGE model card](https://huggingface.co/BAAI/bge-small-en-v1.5) | [Qwen GGUF model card](https://huggingface.co/Qwen/Qwen3-4B-GGUF)

In another shell, activate the same environment and replace `SNAPSHOT_ID` with the ID of each release you want to use for dense or hybrid search. Run `migrate` first if this is a new database. The default `--mode auto` uses hybrid search when all selected builds have embeddings and uses keyword search otherwise. `ask` and `compare` use the local generator in either mode.

```sh
python -m pgmanual --data ../pgdoc-data index SNAPSHOT_ID --embeddings
python -m pgmanual --data ../pgdoc-data ask 17 'Which manifest does pg_basebackup -i require?'
python -m pgmanual --data ../pgdoc-data compare 16 17 'When was incremental base backup introduced?'
python -m pgmanual --data ../pgdoc-data compare 17.5 16.8 'Which server versions support pg_basebackup --incremental?' --role client --other-role server
python -m pgmanual --data ../pgdoc-data search 16 'pg_basebackup --checkpoint' --mode keyword
```

The mixed-role example requires both 16.8 and 17.5 to be indexed. On Linux or WSL2, import 17.5 with `bash scripts/import-wsl.sh 17.5`. The Windows preparation script includes 17.5 by default. The 17.5 client manual explicitly requires server version 17 or later for incremental backup. The 17.4 compatibility paragraph gives minimum versions for general use, WAL streaming, and tar format. It omits the incremental backup minimum. Each result links to the wording in its own snapshot.

Hybrid search fuses exact identifiers, full-text results and exact pgvector cosine search. Cache keys include the serialized text, model revision, pooling, normalization and inference library versions. Comparisons reserve a token allowance for each selected side. Each answer prints release- and role-labeled quotes. The prompt includes the requested releases and roles. In comparisons each evidence ID also carries its release and role, so similar passages from two manuals remain distinguishable. The answer routine checks that explicit PostgreSQL command names and recognized acronyms appear in the retrieved spans or their command labels. Validation checks literal text and evidence identifiers against the final context. A malformed or invalid response gets one retry with a stricter JSON schema. A missing side is reported explicitly. The trace retains the candidate list, packed text, token count, timings, and answer status.

Before displaying a quote, the CLI asks the local model to extract the words that answer the question, checks that they occur verbatim, and asks it to grade that proposed answer against the question and quote. Recognized version-compatibility questions also require explicit version language in the supporting words. The trace records the accepted support spans. If no quote passes review, the CLI reports insufficient evidence. A generator connection failure is reported separately. A comparison or a recognized multi-part question can report partial evidence. The model review can accept irrelevant passages or reject useful ones.

## Evaluation and resource checks

The benchmark runs four cases through the same retrieval, packing and answer functions as the CLI. They cover checkpoint mode, two prerequisites from different pages, and the same client compatibility question on 17.4 and 17.5. The 17.4 compatibility paragraph omits the incremental minimum. The 17.5 paragraph gives it explicitly. The expected outcomes for that pair are abstention and a supported answer, respectively.

For the three-mode run below, index 16.8, 17.4, and 17.5 with `--embeddings` and start the local generator. To evaluate keyword retrieval alone, use `--modes keyword` and omit `--answers`. This still calls the server to measure prompt packing. With the server stopped, that command records retrieval and reports that the tokenizer is unavailable.

Save a separate JSONL file for each index configuration. `score` uses the base Python dependencies and the same retained snapshots. The default cutoff is five candidates in the order offered to the packer.

```sh
python -m pgmanual --data ../pgdoc-data evaluate --answers --modes keyword dense hybrid > run.jsonl
python -m pgmanual --data ../pgdoc-data score run.jsonl --k 5
python -m pgmanual --data ../pgdoc-data score run.jsonl --review-template > reviews.jsonl
# Fill in reviewer and statements for each assessed quote.
python -m pgmanual --data ../pgdoc-data score run.jsonl --reviews reviews.jsonl
```

- **Ranking.** Required-fact Recall@k counts distinct required facts in the top k visible spans, accepting labeled alternate passages. Mean nDCG@k uses graded source-block judgments (2 for direct evidence, 1 for useful background, 0 otherwise), exponential gains, logarithmic discounts, and an ideal ranking over the full labeled pool. Repeated blocks earn gain once. Unjudged hits retain their rank and receive zero gain. Check the judged-hit fraction when comparing new retrievers and extend the pool when coverage drops. The benchmark labels are in `pgmanual/benchmark.py`.
- **Packed evidence and scope.** All-facts coverage requires every fact to survive the actual token budget on an answerable case. The scorecard independently reopens citations and reports the fraction of cases with a release, role or citation violation at retrieval, packing and display. An unavailable tokenizer or generator has an explicit status.
- **Independent answer review.** Each template row gives the question, quote, citation and acceptable source spans for each fact ID. Reopen the citation with `python -m pgmanual --data ../pgdoc-data open CITATION` using the same data directory. Split the quote into its material factual statements. For each, record the claim, whether the citation supports it in context, whether it is correct as presented for this question and release, and the required fact IDs it actually conveys. Equivalent wording counts. A supported statement can cover zero required facts. For example, a statement entry for the manifest is `{"claim":"The reference backup manifest is required.","supported":true,"correct":true,"facts":["manifest"]}`. Use a reviewer independent of the answering model. The template omits retrieval mode and the model's own verdict. Leave `statements` null for pending review. Reviews match the exact case, citation, release, role and quote, so changed answers require fresh judgment.
- **Answer metrics.** Faithfulness counts supported statements out of reviewed statements. Completeness counts correctly supported required facts on assessed, answerable cases. A question passes complete-and-correct only with an answered status, all required facts, valid citations and every statement supported and correct. False completion is measured among assessed responses labeled answered. Unnecessary abstention is measured among fully answerable cases with an answer outcome. The unanswerable case and the version pair have separate results. Every rate includes its denominator. Check pending reviews and case statuses before comparing modes.
- **Latency.** Fresh answer runs measure wall time from retrieval through final answer validation, excluding model startup and benchmark scoring. The report includes nearest-rank p50 and p95 in milliseconds and the sample count. Four cases per mode are a smoke check. The local resource sampler below measures host-wide memory.

For the flat-window comparison, rebuild each release under evaluation with `index SNAPSHOT_ID --embeddings --flat`, using the same snapshot IDs. Repeat the evaluation with the same cutoff and prompt budget. Run `index SNAPSHOT_ID --embeddings` for each release again to republish its structured build.

### End-to-end benchmark on December 7, 2026

On Windows with an RTX 3060, the pinned BGE encoder and Qwen generator ran four cases per mode against the 16.8, 17.4, and 17.5 snapshots. Three cases had answers in the selected manuals and one called for abstention. Latencies cover retrieval through answer validation and exclude model startup. With four runs per mode, the nearest-rank p95 is the slowest run.

| Mode | Mean fact recall@5 | Required facts in answers | Complete answers | p50 | Slowest |
| --- | ---: | ---: | ---: | ---: | ---: |
| Keyword | 100% | 4/5 | 2/3 | 2.27 s | 2.90 s |
| Dense | 83% | 3/5 | 2/3 | 2.64 s | 2.93 s |
| Hybrid | 100% | 5/5 | 3/3 | 1.54 s | 5.52 s |

All 12 runs passed the release, role, and citation checks. Every mode correctly abstained on the 17.4 minimum-version question and cited the explicit server 17+ requirement in 17.5. For the two-part incremental backup question, keyword search put both required facts in the prompt but returned only the manifest requirement. Dense retrieval missed the required manifest wording, and the answer routine abstained. Hybrid answered both parts.

Five additional hybrid checks exercised version comparisons and unfamiliar questions. The CLI cited the `spread` default for both 16.8 and 17.4 and abstained on the unrelated Oracle RAC query. It reported insufficient evidence for the 17.4-client/16.8-server compatibility question. For the 17.5-client/16.8-server pairing, it returned the 17.5 client rule and flagged the gap on the server side.

The 16.8 tar-to-stdout question exposed an unnecessary abstention. The prompt contained the `pg_basebackup` passage saying to use `-` as the destination, but the CLI reported insufficient evidence. The passage also states that the cluster must have no additional tablespaces and that WAL streaming cannot be used.

### Earlier retrieval and resource measurements

In the earlier two-question run with the pinned BGE encoder and Qwen generator, each question had two required source spans. The table counts spans present in the final model input. Both structure-aware hybrid answers also quoted all required facts. The six structure-aware retrieval runs produced zero wrong-release hits and zero invalid citations.

| Question | Structure-aware keyword | Structure-aware dense | Structure-aware hybrid | Flat hybrid |
| --- | ---: | ---: | ---: | ---: |
| 16.8 checkpoint option and default | 2/2 | 2/2 | 2/2 | 2/2 |
| 17.4 reference manifest and WAL summary interval | 2/2 | 1/2 | 2/2 | 1/2 |

On the Windows host, `python scripts/measure.py -- COMMAND ARGUMENTS` samples machine-wide physical RAM, including WSL, and dedicated NVIDIA GPU memory using `nvidia-smi`. The sampler pauses 250 ms between samples while the command is running. These runs used a 16 GB host with an RTX 3060 and a single 4,096-token llama.cpp slot.

| Offline workload | Baseline host RAM | Peak host RAM | Peak dedicated GPU |
| --- | ---: | ---: | ---: |
| BGE indexing, three releases | 13,087 MiB | 13,820 MiB | 1,294 MiB |
| 17.4 manifest and WAL question, including local server startup | 11,726 MiB | 12,827 MiB | 4,281 MiB |
| Retrieval evaluation, index selection and CLI queries, including local server startup | 13,064 MiB | 14,997 MiB | 4,289 MiB |

All measured workloads met the 15 GiB (15,360 MiB) host RAM target and the 10 GB dedicated GPU target. The longest evaluation peaked at 14,997 MiB of host RAM, leaving 363 MiB under the RAM target. Both historical tables predate the extra citation-review calls. Those calls add local inference time.

## Tests

```sh
go test ./...
python -m unittest discover -s tests -v
```

Set `PGDOC_TEST_LLAMA_PORT` to the port of the pinned local llama.cpp server to exercise the citation reviewer with compatibility, backup-location and manifest questions.

Set `PGDOC_TEST_DSN` to a connection string for an isolated PostgreSQL database with pgvector installed to run the database integration tests. The tests create and clean up their own schemas. They use synthetic manuals to check version isolation, missing patches, citation text, repeat indexing, interrupted publication with a second reader, and cached-vector reuse with a synthetic encoder.

For an interruption check on real imported patches, set `PGDOC_TEST_DATA` to the snapshot directory's parent (the same value as `--data`), and set `PGDOC_TEST_OLD` and `PGDOC_TEST_NEW` to two snapshot IDs of the same major, older first. With `PGDOC_TEST_DSN` set, rerun the Python suite. The test interrupts staging after a committed page, checks the previous active patch from another connection, resumes, reopens the old citation and checks the warm replay. Set `PGDOC_TEST_EMBEDDINGS=1` to include pinned BGE vectors.

Manual text is copyright the PostgreSQL Global Development Group and distributed under the PostgreSQL License. The importer downloads upstream material separately. [Official source archives](https://www.postgresql.org/ftp/source/) | [PostgreSQL License](https://www.postgresql.org/about/licence/) | [Documentation build instructions](https://www.postgresql.org/docs/17/docguide-build.html)
