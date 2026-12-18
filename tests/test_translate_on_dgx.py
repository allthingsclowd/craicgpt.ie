"""Translations run on the stock DGX Qwen4 (Graham, 2026-12-18).

"move the translations onto the dgx, I did not investigate if Deepseek had the multi
language capability". On 2026-12-18 the abliterated DeepSeek's `-long` twin took 19-40 min
a language, one at a time; the generate subprocess hit its 3 h cap with only de and es done
and Conductor's retry started a second edition. The translator is now the stock Qwen4 on the
DGX at low, on the proxy's 1800 s `-long` envelope, and its in-app fallback is the same model
on the OTHER box (the M3's llama.cpp), never DeepSeek and never an abliterated build (fleet
#209: a fallback crosses boxes).
"""

import pytest

from content_pipeline.providers import litellm as litellm_mod
from content_pipeline.providers.litellm import (
    LONG_MIN_TIMEOUT_S,
    QWEN4_THINKING_SAMPLING,
    is_abliterated_route,
    is_deepseek_route,
    is_qwen4_route,
    request_timeout_for,
    sampling_for,
    thinking_models,
    thinking_policy,
)

DGX_LOW_LONG = "dgx/vllm/qwen4-35b-a3b-nvfp4-low-long"
M3_LOW_LONG = "m3/llamacpp/qwen4-35b-a3b-q8kxl-low-long"
_ROUTE_VARS = ("WRITE_MODEL", "BRAIN_MODEL", "TRANSLATE_MODEL", "TRANSLATE_FALLBACK_MODEL",
               "JUDGE_MODEL", "JUDGE_FALLBACK_MODEL", "FALLBACK_TEXT_MODEL",
               "LLM_THINKING_MODELS")


@pytest.fixture(autouse=True)
def _code_defaults(monkeypatch):
    # Check the CODE's defaults, whatever host the suite runs on.
    for var in _ROUTE_VARS:
        monkeypatch.delenv(var, raising=False)


def _cfg():
    from content_pipeline.content_config import ContentConfig
    return ContentConfig()


def _box(route: str) -> str:
    return route.split("/", 1)[0]


def test_the_translator_is_the_dgx_qwen4_at_low_on_the_long_envelope():
    cfg = _cfg()
    assert cfg.translate_model == DGX_LOW_LONG
    assert is_qwen4_route(cfg.translate_model)
    assert not is_deepseek_route(cfg.translate_model)
    assert not is_abliterated_route(cfg.translate_model)


def test_the_translators_fallback_is_the_m3_qwen4_on_the_other_box():
    cfg = _cfg()
    assert cfg.translate_fallback_model == M3_LOW_LONG
    assert _box(cfg.translate_fallback_model) != _box(cfg.translate_model)
    assert is_qwen4_route(cfg.translate_fallback_model)
    assert not is_deepseek_route(cfg.translate_fallback_model)
    assert not is_abliterated_route(cfg.translate_fallback_model)


def test_both_translator_routes_can_be_moved_by_env(monkeypatch):
    monkeypatch.setenv("TRANSLATE_MODEL", "dgx/vllm/qwen4-35b-a3b-nvfp4-high-long")
    monkeypatch.setenv("TRANSLATE_FALLBACK_MODEL", "m3/llamacpp/qwen4-35b-a3b-q8kxl-high-long")
    cfg = _cfg()
    assert cfg.translate_model == "dgx/vllm/qwen4-35b-a3b-nvfp4-high-long"
    assert cfg.translate_fallback_model == "m3/llamacpp/qwen4-35b-a3b-q8kxl-high-long"


@pytest.mark.parametrize("route", [DGX_LOW_LONG, M3_LOW_LONG])
def test_translator_routes_think_low_take_the_card_sampling_and_wait_long(route):
    assert route in thinking_models()
    body, _ = thinking_policy(route, 100)
    assert body["reasoning_effort"] == "low"
    # The Qwen4 card's thinking set; never temperature 0.
    assert sampling_for(route, thinking=True, temperature=0) == QWEN4_THINKING_SAMPLING
    llm = litellm_mod.get_litellm_llm(route, temperature=0)  # construction only
    assert llm.temperature == 1.0 and llm.top_p == 0.95
    assert request_timeout_for(route) >= LONG_MIN_TIMEOUT_S
    assert llm.max_retries == 0


def test_translation_falls_back_cross_box_never_to_deepseek(monkeypatch):
    from content_pipeline.generate import translate

    calls = []

    class _LLM:
        def __init__(self, model):
            self.model = model

        def invoke(self, prompt):
            if self.model == DGX_LOW_LONG:
                raise RuntimeError("DGX down")
            return type("R", (), {"content": "hallo"})()

    def _factory(model, **kwargs):
        calls.append(model)
        return _LLM(model)

    monkeypatch.setattr(translate.content_cfg, "translate_model", DGX_LOW_LONG)
    monkeypatch.setattr(translate.content_cfg, "translate_fallback_model", M3_LOW_LONG)
    monkeypatch.setattr(litellm_mod, "get_litellm_llm", _factory)
    assert translate._default_translate("p") == "hallo"
    assert calls == [DGX_LOW_LONG, M3_LOW_LONG]
    assert not any(is_deepseek_route(m) or is_abliterated_route(m) for m in calls)


def test_the_writers_text_path_keeps_its_own_net(monkeypatch):
    # The translator's fallback is its own setting; any other raw-text caller still falls
    # back to FALLBACK_TEXT_MODEL.
    from content_pipeline.generate import writer

    calls = []

    class _LLM:
        def __init__(self, model):
            self.model = model

        def invoke(self, prompt):
            if self.model == writer.content_cfg.write_model:
                raise RuntimeError("unloaded")
            return type("R", (), {"content": "ok"})()

    def _factory(model, **kwargs):
        calls.append(model)
        return _LLM(model)

    monkeypatch.setattr(litellm_mod, "get_litellm_llm", _factory)
    assert writer._default_generate_text("p") == "ok"
    assert calls == [writer.content_cfg.write_model, writer.content_cfg.fallback_text_model]
