"""Hugging Face Transformers / PEFT LoRA / Quantized LLM adapter."""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

from triage_app.models.base import TriagePrediction
from triage_app.services.prompt_guard import (
    build_triage_messages,
    extract_and_validate_llm_json,
)


def compute_sequence_confidence(token_logprobs: list[float]) -> float:
    """Convert generated token log-probabilities to a bounded [0, 1] confidence score."""
    if not token_logprobs:
        return 0.0
    mean_lp = sum(token_logprobs) / len(token_logprobs)
    prob = math.exp(max(min(mean_lp, 0.0), -20.0))
    return round(min(max(prob, 0.0), 1.0), 4)


class HfLlmTriageModel:
    """Inference wrapper for untrained, LoRA-tuned, and quantized causal LLMs."""

    is_placeholder: bool = False

    def __init__(
        self,
        model_version: str,
        base_model_id: str,
        adapter_path: str | Path | None = None,
        quantization: str = "none",
        max_new_tokens: int = 120,
        confidence_threshold: float = 0.70,
        tokenizer: Any | None = None,
        model: Any | None = None,
    ) -> None:
        self.model_version = model_version
        self.base_model_id = base_model_id
        self.adapter_path = Path(adapter_path) if adapter_path else None
        self.quantization = quantization
        self.max_new_tokens = max_new_tokens
        self.confidence_threshold = confidence_threshold
        self._tokenizer = tokenizer
        self._model = model

    def load(self) -> "HfLlmTriageModel":
        """Lazy-load Hugging Face tokenizer, base model, optional LoRA adapter, and quantization."""
        if self._model is not None and self._tokenizer is not None:
            return self

        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:
            raise RuntimeError(
                "transformers and torch are required to load HF LLM models. "
                "Install with: pip install -e '.[llm]'"
            ) from exc

        model_kwargs: dict[str, Any] = {"device_map": "auto"}
        if self.quantization == "4bit":
            from transformers import BitsAndBytesConfig

            model_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_compute_dtype=torch.float16,
            )
        elif self.quantization == "8bit":
            from transformers import BitsAndBytesConfig

            model_kwargs["quantization_config"] = BitsAndBytesConfig(load_in_8bit=True)
        elif self.quantization == "int8_dynamic":
            model_kwargs["device_map"] = "cpu"
            model_kwargs["torch_dtype"] = torch.float32

        tokenizer = AutoTokenizer.from_pretrained(self.base_model_id)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        model = AutoModelForCausalLM.from_pretrained(self.base_model_id, **model_kwargs)

        if self.adapter_path is not None:
            if not self.adapter_path.exists():
                raise FileNotFoundError(
                    f"LoRA adapter path not found: {self.adapter_path}. "
                    "Train and export it via notebooks/train_lora_triage.ipynb first."
                )
            try:
                from peft import PeftModel
            except ImportError as exc:
                raise RuntimeError("peft is required to load LoRA adapters.") from exc
            model = PeftModel.from_pretrained(model, str(self.adapter_path))
            if self.quantization == "int8_dynamic":
                model = model.merge_and_unload()

        if self.quantization == "int8_dynamic":
            model = torch.ao.quantization.quantize_dynamic(
                model, {torch.nn.Linear}, dtype=torch.qint8
            )

        model.eval()
        self._tokenizer = tokenizer
        self._model = model
        return self

    def _generate_raw_with_logprobs(self, scrubbed_text: str) -> tuple[str, list[float]]:
        import torch

        self.load()
        messages = build_triage_messages(scrubbed_text)
        if hasattr(self._tokenizer, "apply_chat_template"):
            prompt_text = self._tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
        else:
            prompt_text = f"{messages[0]['content']}\n\n{messages[1]['content']}\n"

        inputs = self._tokenizer(prompt_text, return_tensors="pt")
        device = next(self._model.parameters()).device
        inputs = {k: v.to(device) for k, v in inputs.items()}
        prompt_len = inputs["input_ids"].shape[1]

        with torch.no_grad():
            outputs = self._model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                do_sample=False,
                return_dict_in_generate=True,
                output_scores=True,
                pad_token_id=self._tokenizer.pad_token_id,
            )

        generated_ids = outputs.sequences[0][prompt_len:]
        raw_text = self._tokenizer.decode(generated_ids, skip_special_tokens=True)

        token_logprobs: list[float] = []
        if getattr(outputs, "scores", None):
            for step_idx, step_logits in enumerate(outputs.scores):
                if step_idx >= len(generated_ids):
                    break
                tok_id = int(generated_ids[step_idx].item())
                log_probs = torch.log_softmax(step_logits[0], dim=-1)
                token_logprobs.append(float(log_probs[tok_id].item()))

        return raw_text, token_logprobs

    def predict(self, scrubbed_text: str) -> TriagePrediction:
        t0 = time.perf_counter()
        raw_output, token_logprobs = self._generate_raw_with_logprobs(scrubbed_text)
        valid, parsed = extract_and_validate_llm_json(raw_output)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        if not valid or parsed is None:
            # Invalid JSON/enum falls back safely with raw_json_valid=False & 0.0 confidence,
            # ensuring the triage layer routes it to the human review queue.
            return TriagePrediction(
                category="other",
                severity="medium",
                component="unknown",
                summary="Model produced invalid structured output; requires human review.",
                confidence=0.0,
                field_confidences={"category": 0.0, "severity": 0.0, "component": 0.0},
                model_version=self.model_version,
                raw_json_valid=False,
                latency_ms=elapsed_ms,
            )

        conf = compute_sequence_confidence(token_logprobs)
        return TriagePrediction(
            category=parsed["category"],
            severity=parsed["severity"],
            component=parsed["component"],
            summary=parsed["summary"],
            confidence=conf,
            field_confidences={"category": conf, "severity": conf, "component": conf},
            model_version=self.model_version,
            raw_json_valid=True,
            latency_ms=elapsed_ms,
        )

