# Engineering & ML Decisions

## 1. Single Modular Monolith + SQLite (No Kubernetes or Microservices)
- **Options:** (A) Microservices (API gateway, triage service, review service, worker pods) on Kubernetes; (B) Single modular monolith in Python/FastAPI with strict internal layers (`api/`, `services/`, `models/`, `db/`) and SQLite in WAL mode.
- **Choice:** Option B — Modular monolith with SQLite WAL.
- **Trade-off:** Microservices and Kubernetes add network serialization, distributed tracing, deployment manifests, and multi-service failure modes that are unnecessary for a single-team support triage workload. A modular monolith keeps strict layer boundaries in-process, eliminates network hops, makes model rollback a single config change, and scales vertically to thousands of tickets/day with zero cluster overhead. The downside is single-node scaling ceiling, which we will measure honestly via load testing in Phase 7.

## 2. Deterministic Regex PII Scrubbing Before Storage or Inference
- **Options:** (A) Heavy NER/LLM-based PII detector; (B) Deterministic ordered regex scrubber replacing structured PII/secrets with canonical tokens (`[EMAIL]`, `[PHONE]`, `[IP]`, `[CARD]`, `[SECRET]`, `[ID]`, `[USER]`).
- **Choice:** Option B — Deterministic regex scrubber.
- **Trade-off:** Sub-millisecond latency, zero external dependencies, deterministic testability, and zero risk of leaking PII to a third-party model before scrubbing. The trade-off is lower recall on unstructured personal names appearing mid-paragraph without greeting/header context.

## 3. Group-Aware Stratified Split + Scrub-First Deduplication
- **Options:** (A) Random row split; (B) Scrub-first deduplication followed by greedy group-stratified split on `group_id`.
- **Choice:** Option B.
- **Trade-off:** Random splitting leaks near-duplicate incident reports across train/dev/test and inflates evaluation metrics. Group splitting prevents leakage at the cost of slightly coarser split ratios when group sizes vary.

## 4. Confidence Method & Dev-Only Cutoff Calibration
- **Options:** (A) Mean probability across `category`, `severity`, `component`; (B) Weakest-link `min(P_cal(category), P_cal(severity), P_cal(component))` using temperature scaling and a threshold selected strictly on the `dev` split (with a `0.50` floor).
- **Choice:** Option B — Weakest-link calibrated probability (`min` across heads), with `T` and cutoff selected on `dev` only.
- **Trade-off:** Averaging probabilities hides a high-risk uncertainty (e.g., 0.96 category confidence masking 0.40 severity confidence on a potential `critical` outage). Taking the minimum routes any uncertain field to human review, trading a modest review-queue rate (`~3–5%`) for higher precision on auto-approved tickets, while keeping `test` untouched during tuning.

## 5. Three-Head TF-IDF + Balanced Logistic Regression Baseline
- **Options:** (A) Single flattened multi-label classifier; (B) Shared TF-IDF (1–2 ngrams) with three separate `LogisticRegression(class_weight="balanced")` heads and extractive summary fallback.
- **Choice:** Option B.
- **Trade-off:** Separate heads expose per-field calibrated probabilities for confidence gating, handle class imbalance (`other`, `critical`) cleanly, and run in `<10 ms` on CPU with ~152 MB RSS. It cannot synthesize abstractive summaries or reason over subtle unseen phrasing, motivating the Phase 3 LoRA LLM comparison.

## 6. Small LLM Selection (`Qwen/Qwen2.5-1.5B-Instruct`) + PEFT LoRA + Config Registry
- **Options:** (A) Full fine-tuning of a 7B model; (B) PEFT LoRA (`r=16`, `lora_alpha=32`) on a ~1.5B instruct model (`Qwen/Qwen2.5-1.5B-Instruct`) with a config-driven `ModelRegistry` (`config/models.yaml`) supporting instant switch/rollback to `tfidf-v1`.
- **Choice:** Option B.
- **Trade-off:** A 1.5B instruct model fits comfortably inside a free Colab/Kaggle 16 GB GPU (and supports 4-bit NF4 or CPU dynamic int8 quantization) while retaining strong JSON instruction-following. Keeping `tfidf-v1` as the default/rollback version in `config/models.yaml` ensures zero-GPU CI and instant rollback if an LLM update increases latency or fails JSON validation.

## 7. LLM Confidence Scoring via Sequence Mean Token Log-Probability
- **Options:** (A) Self-reported confidence integer inside generated JSON; (B) Geometric mean token probability (`exp(mean_logprob)`) across generated tokens, gated on strict JSON schema validation (`raw_json_valid`).
- **Choice:** Option B.
- **Trade-off:** LLMs are poorly calibrated when asked to verbally output a confidence score, and verbal scores are vulnerable to prompt injection. Token log-probabilities reflect actual model uncertainty during decoding and immediately drop to `0.0` whenever schema/enum validation fails.

## 8. Bounded Timeout + Manual Review Fallback in `TriageService`
- **Options:** (A) Return HTTP 500 if model inference throws or hangs; (B) Run inference in a bounded worker thread with `MODEL_TIMEOUT_SECONDS` and convert any exception/timeout into a persisted `pending_review` (`review_reason="model_error"`) record.
- **Choice:** Option B.
- **Trade-off:** A support ticket is never dropped when a model OOMs, times out, or produces invalid output. The trade-off is that prolonged model outages grow the human review queue, which is monitored on the dashboard.

## 9. Plain HTML/CSS/JS UI with DOM Text Escaping (`textContent`)
- **Options:** (A) React/Vite SPA with a separate Node build pipeline; (B) Plain HTML/CSS/JS served directly by FastAPI, rendering untrusted ticket strings exclusively via `textContent`.
- **Choice:** Option B.
- **Trade-off:** Zero Node/npm build step, instant serving from FastAPI, mobile-friendly responsive grid, and XSS protection even if a ticket contains raw `<script>` tags. The trade-off is manual DOM updates instead of reactive state binding, which is easy to maintain across 3 focused screens.

## 10. In-Process CSV Batch Worker (`max_workers=1`) + Content-Hash Idempotency
- **Options:** (A) Separate Celery + Redis broker; (B) In-process single-worker `ThreadPoolExecutor` persisting `batch_jobs` progress in SQLite and deduplicating rows by scrubbed `text_hash`.
- **Choice:** Option B.
- **Trade-off:** Avoids extra infrastructure (Redis/broker) in a single-node deployment while preventing SQLite write-lock contention (`max_workers=1`), resuming cleanly from `processed_rows` on transient retry, and guaranteeing zero duplicate tickets across retries or re-uploads. The trade-off is that in-flight jobs do not survive a hard process kill without re-uploading (which safely deduplicates already-processed rows).

## 11. Distribution Drift Monitoring via PSI & Category Proportion Shift
- **Options:** (A) Complex embedding drift detector; (B) Population Stability Index (PSI) and category percentage deltas comparing the recent ticket window (`n <= 200`, gated on `n >= 20`) against the `dev` baseline distribution.
- **Choice:** Option B.
- **Trade-off:** Zero model overhead, interpretable per-category shifts (`delta_pct`), and honest `insufficient_data` status below 20 tickets. It detects label-mix shifts rather than subtle vocabulary drift inside a fixed category.

## 12. HMAC-Signed Session Auth + In-Memory Per-IP Rate Limiting
- **Options:** (A) External OAuth/Redis rate-limiter stack; (B) Constant-time reviewer credential check issuing HMAC-SHA256 `HttpOnly` session cookies (plus Bearer token support) and an in-memory sliding-window per-IP rate limiter.
- **Choice:** Option B.
- **Trade-off:** Zero external dependencies and full testability for a single-node deployment. The trade-off is single-process state for rate-limit counters and single-reviewer env-configured credentials; multi-tenant RBAC would require a `users` table and shared store later.

