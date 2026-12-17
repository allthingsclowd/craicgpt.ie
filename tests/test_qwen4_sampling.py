"""Qwen4 takes the model card's sampling, by route NAME (2026-12-05).

The card (https://huggingface.co/Qwen/Qwen4-35B-A3B) gives two sets and no temperature-0
mode: thinking = temperature 1.0 / top_p 0.95; non-thinking = temperature 0.7 / top_p 0.8 /
presence_penalty 1.5. Every other model keeps exactly what its call site sent before (a
non-Qwen4 judge would keep temperature 0, a call that names none the configured 0.8), except
DeepSeek, which takes its own card's set (tests/test_deepseek_writer.py). Since 2026-12-17 the
judge is the stock Qwen4 `-low` on the DGX and its fallback the M3's, and both take the card's
thinking set whatever the judge's call site sent.
"""

import pytest

from content_pipeline.providers import litellm as litellm_mod
from content_pipeline.providers.litellm import (
    agentic_thinking_kwargs,
    get_litellm_llm,
    is_qwen4_route,
    sampling_for,
    thinking_policy,
    thinks,
)

THINKING_SET = {"temperature": 1.0, "top_p": 0.95}
NON_THINKING_SET = {"temperature": 0.7, "top_p": 0.8, "presence_penalty": 1.5}

PINNED_LOW = "dgx/vllm/qwen4-35b-a3b-nvfp4-low"
BARE = "dgx/vllm/qwen4-35b-a3b-nvfp4"
M3_BARE = "m3/llamacpp/qwen4-35b-a3b-q8kxl"
M3_LOW = "m3/llamacpp/qwen4-35b-a3b-q8kxl-low"
# A non-Qwen4, non-DeepSeek route that keeps its call site's temperature (any will do).
OTHER = "m3/mlx/qwen3-coder-next-4bit"
M3_ALTERNATIVE = "m3/mlx/qwen3.6-35b-a3b-unsloth-8bit"
NOT_QWEN4 = (OTHER, M3_ALTERNATIVE, M3_ALTERNATIVE + "-long",
             "m3/mlx/glm-4.7-flash-8bit", "gpuvm/ollama/qwen3-8b", "frontier/claude-opus-5-5")
OFF_BODY = {"chat_template_kwargs": {"enable_thinking": False}}


@pytest.fixture(autouse=True)
def _default_policy(monkeypatch):
    monkeypatch.delenv("LLM_THINKING_MODELS", raising=False)


# ── the helper ───────────────────────────────────────────────────────────────
def test_a_qwen4_name_that_thinks_takes_the_cards_thinking_set_whatever_the_caller_sent():
    for base in (BARE, M3_BARE):
        for level in ("", "-high", "-low"):
            for envelope in ("", "-long"):
                name = f"{base}{level}{envelope}"
                assert sampling_for(name, thinking=True, temperature=0) == THINKING_SET, name
                assert sampling_for(name, thinking=True, temperature=0.8) == THINKING_SET, name


def test_a_bare_qwen4_name_with_thinking_off_takes_the_cards_non_thinking_set():
    assert sampling_for(BARE, thinking=False, temperature=0) == NON_THINKING_SET
    assert sampling_for(M3_BARE + "-long", thinking=False, temperature=0.8) == NON_THINKING_SET


def test_any_other_model_keeps_exactly_what_its_call_site_sent():
    for name in NOT_QWEN4:
        assert not is_qwen4_route(name), name
        for thinking in (True, False):
            assert sampling_for(name, thinking=thinking, temperature=0) == {"temperature": 0}, name
            assert sampling_for(name, thinking=thinking, temperature=0.8) == {"temperature": 0.8}


def test_no_retired_name_is_treated_as_qwen4_any_more():
    # Flash-Next's retired name was shimmed as Qwen4 until 2026-12-17; nothing names it now
    # (its replacement is dgx/vllm/qwen4-35b-a3b-nvfp4-low).
    retired = "dgx/vllm/qwen3.8-flash-next-fp4"
    for name in (retired, retired + "-long"):
        assert not is_qwen4_route(name), name
        assert name not in litellm_mod.thinking_models(), name


def test_the_sets_are_copies_a_caller_cannot_corrupt():
    sampling_for(PINNED_LOW, thinking=True, temperature=0)["temperature"] = 0
    assert sampling_for(PINNED_LOW, thinking=True, temperature=0) == THINKING_SET


# ── which set: does this call think? ─────────────────────────────────────────
def test_a_pinned_name_thinks_even_when_the_body_says_off():
    # The proxy drops a caller's chat_template_kwargs on a pinned name: the name decides.
    for name in (PINNED_LOW, PINNED_LOW + "-long", BARE + "-high", M3_LOW, M3_LOW + "-long"):
        assert thinks(name, OFF_BODY), name
        assert thinks(name, None), name


def test_a_bare_name_thinks_unless_the_body_turns_it_off():
    assert thinks(BARE, None)
    assert thinks(BARE, {"chat_template_kwargs": {"enable_thinking": True}})
    assert not thinks(BARE, OFF_BODY)
    assert not thinks(BARE + "-long", OFF_BODY)


def test_a_top_level_reasoning_effort_of_none_is_off_on_any_name():
    # A caller's top-level reasoning_effort overrides the name; "none" is the one off value.
    for name in (BARE, PINNED_LOW, M3_LOW):
        assert not thinks(name, {"reasoning_effort": "none"}), name


# ── the factory: every text call goes through it ─────────────────────────────
def _sent(llm) -> dict:
    return {k: getattr(llm, k) for k in ("temperature", "top_p", "presence_penalty")}


def test_the_factory_sends_the_thinking_set_to_the_writer_route_at_any_requested_temperature():
    body, tokens = thinking_policy(PINNED_LOW, 8000)
    for requested in (None, 0, 0.9):
        llm = get_litellm_llm(PINNED_LOW, temperature=requested, max_tokens=tokens, extra_body=body)
        assert _sent(llm) == {**THINKING_SET, "presence_penalty": None}, requested


def test_the_factory_sends_the_thinking_set_to_an_agent_loop_on_qwen4():
    # The brain (configured temperature) and the rubric judge (temperature 0) build this way.
    for requested in (None, 0):
        llm = get_litellm_llm(PINNED_LOW, temperature=requested, **agentic_thinking_kwargs(PINNED_LOW))
        assert _sent(llm) == {**THINKING_SET, "presence_penalty": None}, requested


def test_the_factory_sends_the_non_thinking_set_to_a_bare_qwen4_name_told_not_to_think(monkeypatch):
    monkeypatch.setenv("LLM_THINKING_MODELS", "")
    body, tokens = thinking_policy(BARE, 8000)
    assert body == OFF_BODY
    llm = get_litellm_llm(BARE, temperature=0, max_tokens=tokens, extra_body=body)
    assert _sent(llm) == NON_THINKING_SET


def test_a_non_qwen4_judge_would_keep_temperature_zero_and_nothing_else():
    llm = get_litellm_llm(OTHER, temperature=0, **agentic_thinking_kwargs(OTHER))
    assert _sent(llm) == {"temperature": 0, "top_p": None, "presence_penalty": None}
    body, tokens = thinking_policy(OTHER, 4096)
    llm = get_litellm_llm(OTHER, temperature=0, max_tokens=tokens, extra_body=body)
    assert _sent(llm) == {"temperature": 0, "top_p": None, "presence_penalty": None}


def test_the_judge_and_its_fallback_are_qwen4_and_take_the_cards_thinking_set(monkeypatch):
    # 2026-12-17: the judge is the DGX Qwen4 `-low`, its fallback the M3's. Both judges' call
    # sites ask for temperature 0; neither may reach Qwen4.
    from content_pipeline.content_config import ContentConfig

    for var in ("JUDGE_MODEL", "JUDGE_FALLBACK_MODEL", "FALLBACK_TEXT_MODEL"):
        monkeypatch.delenv(var, raising=False)

    cfg = ContentConfig()
    assert (cfg.judge_model, cfg.judge_fallback_model) == (PINNED_LOW, M3_LOW)
    for route in (cfg.judge_model, cfg.judge_fallback_model):
        llm = get_litellm_llm(route, temperature=0, **agentic_thinking_kwargs(route))
        assert _sent(llm) == {**THINKING_SET, "presence_penalty": None}, route
        body, tokens = thinking_policy(route, 4096)
        llm = get_litellm_llm(route, temperature=0, max_tokens=tokens, extra_body=body)
        assert _sent(llm) == {**THINKING_SET, "presence_penalty": None}, route


def test_a_non_qwen4_route_keeps_the_configured_temperature(monkeypatch):
    monkeypatch.setattr(litellm_mod.content_cfg, "temperature", 0.8)
    body, tokens = thinking_policy(OTHER, 8000)
    llm = get_litellm_llm(OTHER, temperature=None, max_tokens=tokens, extra_body=body)
    assert _sent(llm) == {"temperature": 0.8, "top_p": None, "presence_penalty": None}
    assert _sent(get_litellm_llm(OTHER, temperature=0.9))["temperature"] == 0.9


# ── the Qwen3.6 MoE (parked by the fleet 2026-12-09) was neither thinking nor Qwen4 ──
def test_the_m3_qwen36_alternative_is_neither_a_thinking_route_nor_qwen4():
    for name in (M3_ALTERNATIVE, M3_ALTERNATIVE + "-long"):
        assert name not in litellm_mod.thinking_models(), name
        assert thinking_policy(name, 8000) == (OFF_BODY, 8000), name
        assert agentic_thinking_kwargs(name) == {}, name
        llm = get_litellm_llm(name, temperature=0)
        assert _sent(llm) == {"temperature": 0, "top_p": None, "presence_penalty": None}, name
