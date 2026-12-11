# Support Ticket Triage System

A production-minded IT/software support ticket triage system built as a modular monolith with PII scrubbing, human-in-the-loop review, model version switching/rollback, and ML/LLM benchmarking.

> **Status:** All 7 planned phases complete. Live local server, tests (`26 passed`), lint, CI workflow, Docker setup, and API load test are verified; GPU LLM benchmarking (`llm-base`, `llm-lora`, `llm-quantized`) awaits running [notebooks/train_lora_triage.ipynb](notebooks/train_lora_triage.ipynb) on Colab/Kaggle GPU.

## System Architecture

```text
  [Ticket / CSV Upload]
            │
            ▼
  ┌───────────────────┐
  │  FastAPI Layer    │  (auth, input & rate limits)
  └─────────┬─────────┘
            ▼
  ┌───────────────────┐
  │  Business Logic   │  PII Scrubber ──► Prompt Guard ──► Confidence Gate
  └─────────┬─────────┘                                         │
            │                                      low conf / invalid / error
            ▼                                                   ▼
  ┌───────────────────┐                              ┌─────────────────────┐
  │   Model Layer     │  config-driven registry      │ Human Review Queue  │
  │ (TF-IDF / LLM)    │  (switch & rollback)         │ (correct & approve) │
  └─────────┬─────────┘                              └──────────┬──────────┘
            │                                                   │
            └───────────────────────┬───────────────────────────┘
                                    ▼
                          ┌───────────────────┐
                          │   SQLite (WAL)    │
                          └───────────────────┘
```

## Setup (Local Development)

```bash
pip install -e ".[dev]"
python scripts/generate_data.py
python scripts/train_baseline.py
python scripts/evaluate_models.py
python scripts/check_model_gate.py
pytest

# Run the FastAPI server + Web UI
uvicorn triage_app.api.app:app --reload
```

Open in your browser:
- **Triage UI:** `http://127.0.0.1:8000/`
- **Review Queue UI:** `http://127.0.0.1:8000/review`
- **Dashboard UI:** `http://127.0.0.1:8000/dashboard`
- **Interactive API Docs:** `http://127.0.0.1:8000/docs`

### Docker Run
```bash
docker compose up --build
```

### API Endpoints
- `GET /health` — active model version & placeholder flag
- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me` — HMAC-signed reviewer session auth
- `POST /api/triage` — rate-limited; scrub PII, classify ticket, route low-confidence/errors to review
- `GET /api/tickets/{ticket_id}` & `DELETE /api/tickets/{ticket_id}` (auth) — inspect or delete ticket data
- `GET /api/reviews` & `POST /api/reviews/{ticket_id}` (auth) — list pending items, correct & approve
- `GET /api/dashboard` — counts, severity/category mix, p50/p95 latency, correction rate
- `GET /api/monitoring` — error rate, review rate, p50/p95 latency, and ticket-type drift (`PSI` & category shifts vs dev baseline)
- `POST /api/batches` (rate-limited), `GET /api/batches`, `GET /api/batches/{batch_id}` — CSV batch upload, status, retries & deduplication
- `GET /api/models`, `POST /api/models/switch` (auth), `POST /api/models/rollback` (auth) — config-driven model switching

### Training & Benchmarking the Small LLM (Colab / Kaggle GPU)

1. Open [notebooks/train_lora_triage.ipynb](notebooks/train_lora_triage.ipynb) in Google Colab (T4 GPU) or Kaggle (T4/P100 GPU) with `data/processed/{train,dev,test}.jsonl`.
2. Run all cells to benchmark untrained `Qwen/Qwen2.5-1.5B-Instruct`, fine-tune with PEFT LoRA, calibrate its confidence cutoff on `dev`, and benchmark 4-bit NF4 quantization.
3. Copy the exported `data/artifacts/hf_models/llm-lora/` and `data/artifacts/llm_eval_results.json` back into this repo, then re-run `python scripts/evaluate_models.py` and switch `ACTIVE_MODEL_VERSION=llm-lora` (or `llm-quantized`).

## Labelling Rules & Dataset

See [docs/LABELLING_RULES.md](docs/LABELLING_RULES.md) for the taxonomy, tie-breaker rules, grouping, and PII redaction rules.

- Raw synthetic tickets are scrubbed **before** deduplication and persistence.
- Deduplication runs on normalized scrubbed text hashes.
- Splits (`train` / `dev` / `test`) are **group-aware** (`group_id`) so related incident tickets never cross split boundaries.
- Current generated dataset (`python scripts/generate_data.py`): `658` raw tickets → `77` duplicates removed → `581` clean unique tickets (`1406` PII items redacted), split into `train=405` (`204` groups), `dev=88` (`27` groups), `test=88` (`27` groups).

## Benchmark Results (Test Split, n=88)

| Model | Macro-F1 (Avg) | Category F1 | Severity F1 | Component Acc | Valid JSON | Latency p50 / p95 | RSS Memory | Review Rate (@ dev cutoff) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `tfidf-v1` (TF-IDF + LogReg) | 0.9681 | 1.0000 | 0.9362 | 1.0000 | 100.0% | 7.88 / 13.01 ms | 152.3 MB | 4.55% (`cutoff=0.5`) |
| `llm-base` (Untrained `Qwen2.5-1.5B-Instruct`) | _Awaiting GPU notebook run_ | — | — | — | — | — | — | — |
| `llm-lora` (PEFT LoRA) | _Awaiting GPU notebook run_ | — | — | — | — | — | — | — |
| `llm-quantized` (4-bit NF4 / int8) | _Awaiting GPU notebook run_ | — | — | — | — | — | — | — |
| `placeholder-dev` (Keyword stub, `is_placeholder=True`) | _Not benchmarked (smoke test only)_ | — | — | — | — | — | — | — |

- Dev-set calibration (`tfidf-v1`, `n=88`): temperature `T=0.4` per head, confidence `min(P_cat, P_sev, P_comp)`, cutoff `0.50` chosen on dev (`accepted_exact_acc=1.0000` on dev; improves test exact accuracy from `0.9432` overall to `0.9643` on auto-approved tickets).

## API Load Test Results (`POST /api/triage`, `tfidf-v1`, Local Single-Node)

Measured with `python scripts/load_test.py --self-contained --levels 1,10,25,50,100 --requests-per-level 100` (rate limiter raised to `100000/min` to measure server ceiling):

| Concurrency | Requests | RPS | OK (200) | Errors | p50 (ms) | p95 (ms) | p99 (ms) | Server RSS |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 100 | 40.8 | 100 | 0 | 22.67 | 31.48 | 47.04 | 176.6 MB |
| 10 | 100 | 87.5 | 100 | 0 | 87.48 | 244.65 | 305.80 | 179.8 MB |
| 25 | 100 | 47.2 | 100 | 0 | 360.28 | 1013.54 | 1413.09 | 185.1 MB |
| 50 | 100 | 54.0 | 100 | 0 | 627.25 | 1178.37 | 1267.40 | 187.9 MB |
| 100 | 100 | 47.6 | 100 | 0 | 1078.33 | 1674.22 | 1905.05 | 194.9 MB |

- **Observed ceiling:** Peak throughput is **87.5 RPS** at concurrency `10` (`p95 = 244.65 ms`, `0` errors). Above concurrency `10`, queuing on the 2-thread model timeout executor and single SQLite WAL writer caps throughput around `47–54 RPS` and pushes `p95 > 1 s`.

## Current Limitations

- Synthetic data uses rule-based scenario templates + cross-severity/negation variations rather than real production tickets; TF-IDF still achieves high category F1 (`1.0000`) because domain keywords remain relatively separable.
- Regex-based PII scrubbing catches structured identifiers (emails, phones, IPs, cards, secrets, explicit name intros/headers) but cannot detect arbitrary unlabelled first names mid-sentence.
- Extractive summaries in `tfidf-v1` copy/clean the first sentence rather than rewriting it; generative summaries require running the Colab/Kaggle LLM notebook.
- Single-process in-memory rate limiter resets on restart and assumes single-instance deployment (documented trade-off in [DECISIONS.md](DECISIONS.md)).
- GPU LLM evaluation results (`llm-base`, `llm-lora`, `llm-quantized`) are not yet populated until [notebooks/train_lora_triage.ipynb](notebooks/train_lora_triage.ipynb) is run on a GPU.

