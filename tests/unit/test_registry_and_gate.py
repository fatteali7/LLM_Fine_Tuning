"""Unit tests for model registry switching/rollback, LLM wrapper stub, and CI quality gate."""

from pathlib import Path
from types import SimpleNamespace

import nbformat
import torch

from scripts.check_model_gate import check_candidate_against_gate
from triage_app.models.hf_llm_model import HfLlmTriageModel, compute_sequence_confidence
from triage_app.models.registry import ModelRegistry


class _FakeTestStubTokenizer:
    """Test-only fake tokenizer stub (never used for real evaluation)."""

    pad_token_id = 0

    def __call__(self, text: str, return_tensors: str = "pt"):
        return {"input_ids": torch.tensor([[1, 2, 3]])}

    def decode(self, ids, skip_special_tokens: bool = True) -> str:
        return self._response_text


class _FakeTestStubModel:
    """Test-only fake causal LM stub returning fixed logits and token IDs."""

    def __init__(self) -> None:
        self._param = torch.nn.Parameter(torch.zeros(1))

    def parameters(self):
        return iter([self._param])

    def generate(self, **kwargs):
        seq = torch.tensor([[1, 2, 3, 4, 5]])
        # Two generated token steps with high probability on token 4 and token 5.
        logits_step1 = torch.full((1, 10), -10.0)
        logits_step1[0, 4] = 0.0
        logits_step2 = torch.full((1, 10), -10.0)
        logits_step2[0, 5] = 0.0
        return SimpleNamespace(sequences=seq, scores=[logits_step1, logits_step2])


def test_registry_loads_switches_and_rolls_back(monkeypatch):
    monkeypatch.delenv("ACTIVE_MODEL_VERSION", raising=False)
    registry = ModelRegistry(Path("config/models.yaml"))
    assert registry.active_version == "tfidf-v1"

    m_tfidf = registry.get_model()
    assert m_tfidf.is_placeholder is False

    switched = registry.switch_version("placeholder-dev")
    assert switched == "placeholder-dev"
    m_stub = registry.get_model()
    assert m_stub.is_placeholder is True

    rolled_back = registry.rollback()
    assert rolled_back == "tfidf-v1"


def test_hf_llm_wrapper_parses_json_and_handles_invalid_output():
    tok = _FakeTestStubTokenizer()
    tok._response_text = (
        '{"category":"billing","severity":"high",'
        '"component":"payments-api","summary":"Checkout card errors"}'
    )
    llm = HfLlmTriageModel(
        model_version="llm-test-stub",
        base_model_id="unused",
        tokenizer=tok,
        model=_FakeTestStubModel(),
    )
    pred = llm.predict("Checkout failing with 502")
    assert pred.raw_json_valid is True
    assert pred.category == "billing"
    assert pred.confidence > 0.9

    # Invalid JSON forces raw_json_valid=False and confidence=0.0 for review routing
    tok._response_text = "Sorry, I cannot classify this ticket."
    bad_pred = llm.predict("Checkout failing with 502")
    assert bad_pred.raw_json_valid is False
    assert bad_pred.confidence == 0.0
    assert compute_sequence_confidence([]) == 0.0


def test_quality_gate_blocks_regressions_and_placeholders():
    gate_cfg = {
        "min_macro_f1": 0.85,
        "min_component_accuracy": 0.85,
        "min_valid_json_rate": 0.95,
        "max_macro_f1_drop_vs_baseline": 0.02,
        "disallow_placeholder": True,
    }
    baseline = {
        "model_version": "tfidf-v1",
        "macro_f1": 0.96,
        "component_accuracy": 0.98,
        "valid_json_rate": 1.0,
        "is_placeholder": False,
    }

    assert check_candidate_against_gate(baseline, gate_cfg, baseline=baseline) == []

    worse = dict(baseline, model_version="bad-llm", macro_f1=0.90)
    failures = check_candidate_against_gate(worse, gate_cfg, baseline=baseline)
    assert any("regressed" in f for f in failures)

    placeholder = dict(baseline, model_version="placeholder-dev", is_placeholder=True)
    failures_ph = check_candidate_against_gate(placeholder, gate_cfg, baseline=baseline)
    assert any("is_placeholder" in f for f in failures_ph)


def test_colab_notebook_is_valid_nbformat():
    nb = nbformat.read(Path("notebooks/train_lora_triage.ipynb"), as_version=4)
    assert len(nb.cells) >= 6

