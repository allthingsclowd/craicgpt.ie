"""Qwen4 takes the model card's sampling, by route NAME (2026-12-05).

The card (https://huggingface.co/Qwen/Qwen4-35B-A3B) gives two sets and no temperature-0
mode: thinking = temperature 1.0 / top_p 0.95; non-thinking = temperature 0.7 / top_p 0.8 /
presence_penalty 1.5. Every other model keeps exactly what its call site sent before: the
judge (the 27B) keeps temperature 0, a call that names none the configured 0.8. When the judge
is unavailable the original model validates, the stock Qwen4 `-low`, and it takes the card's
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
SHIMMED_FLASH = "dgx/vllm/qwen3.8-flash-next-fp4"
JUDGE = "m3/mlx/qwen3.8-27b-8bit"
RETIRED_JUDGE = "m3/mlx/qwen3-coder-next-4bit"
M3_ALTERNATIVE = "m3/mlx/qwen3.6-35b-a3b-unsloth-8bit"
NOT_QWEN4 = (JUDGE, RETIRED_JUDGE, M3_ALTERNATIVE, M3_ALTERNATIVE + "-long",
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


def test_the_shimmed_flash_next_name_is_qwen4_while_the_fleet_answers_it_from_qwen4():
    for name in (SHIMMED_FLASH, SHIMMED_FLASH + "-long"):
        assert is_qwen4_route(name), name
        assert sampling_for(name, thinking=True, temperature=0) == THINKING_SET, name


def test_the_sets_are_copies_a_caller_cannot_corrupt():
    sampling_for(PINNED_LOW, thinking=True, temperature=0)["temperature"] = 0
    assert sampling_for(PINNED_LOW, thinking=True, temperature=0) == THINKING_SET


# ── which set: does this call think? ─────────────────────────────────────────
def test_a_pinned_name_thinks_even_when_the_body_says_off():
    # The proxy drops a caller's chat_template_kwargs on a pinned name: the name decides.
    for name in (PINNED_LOW, PINNED_LOW + "-long", BARE + "-high", SHIMMED_FLASH, SHIMMED_FLASH + "-long"):
        assert thinks(name, OFF_BODY), name
        assert thinks(name, None), name


def test_a_bare_name_thinks_unless_the_body_turns_it_off():
    assert thinks(BARE, None)
    assert thinks(BARE, {"chat_template_kwargs": {"enable_thinking": True}})
    assert not thinks(BARE, OFF_BODY)
    assert not thinks(BARE + "-long", OFF_BODY)


def test_a_top_level_reasoning_effort_of_none_is_off_on_any_name():
    # A caller's top-level reasoning_effort overrides the name; "none" is the one off value.
    for name in (BARE, PINNED_LOW, SHIMMED_FLASH):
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


def test_the_judge_keeps_temperature_zero_and_nothing_else():
    llm = get_litellm_llm(JUDGE, temperature=0, **agentic_thinking_kwargs(JUDGE))
    assert _sent(llm) == {"temperature": 0, "top_p": None, "presence_penalty": None}
    body, tokens = thinking_policy(JUDGE, 4096)
    llm = get_litellm_llm(JUDGE, temperature=0, max_tokens=tokens, extra_body=body)
    assert _sent(llm) == {"temperature": 0, "top_p": None, "presence_penalty": None}


def test_the_judges_fallback_is_the_original_model_and_takes_the_cards_thinking_set(monkeypatch):
    from content_pipeline.content_config import ContentConfig

    monkeypatch.delenv("JUDGE_FALLBACK_MODEL", raising=False)
    monkeypatch.delenv("FALLBACK_TEXT_MODEL", raising=False)

    fallback = ContentConfig().judge_fallback_model
    assert fallback == PINNED_LOW
    llm = get_litellm_llm(fallback, temperature=0, **agentic_thinking_kwargs(fallback))
    assert _sent(llm) == {**THINKING_SET, "presence_penalty": None}
    body, tokens = thinking_policy(fallback, 4096)
    llm = get_litellm_llm(fallback, temperature=0, max_tokens=tokens, extra_body=body)
    assert _sent(llm) == {**THINKING_SET, "presence_penalty": None}


def test_a_non_qwen4_route_keeps_the_configured_temperature(monkeypatch):
    monkeypatch.setattr(litellm_mod.content_cfg, "temperature", 0.8)
    body, tokens = thinking_policy(JUDGE, 8000)
    llm = get_litellm_llm(JUDGE, temperature=None, max_tokens=tokens, extra_body=body)
    assert _sent(llm) == {"temperature": 0.8, "top_p": None, "presence_penalty": None}
    assert _sent(get_litellm_llm(JUDGE, temperature=0.9))["temperature"] == 0.9


# ── the Qwen3.6 MoE (parked by the fleet 2026-12-09) was neither thinking nor Qwen4 ──
def test_the_m3_qwen36_alternative_is_neither_a_thinking_route_nor_qwen4():
    for name in (M3_ALTERNATIVE, M3_ALTERNATIVE + "-long"):
        assert name not in litellm_mod.thinking_models(), name
        assert thinking_policy(name, 8000) == (OFF_BODY, 8000), name
        assert agentic_thinking_kwargs(name) == {}, name
        llm = get_litellm_llm(name, temperature=0)
        assert _sent(llm) == {"temperature": 0, "top_p": None, "presence_penalty": None}, name


# ── the retired name, through the factory: what the host env still asks for ──
def test_the_factory_builds_the_retired_flash_next_name_as_qwen4_thinking_at_low(monkeypatch):
    # /etc/craicgpt.env on .75 named this route for WRITE_MODEL and BRAIN_MODEL when this
    # was written, and env beats the default: until it moves, every writer, translator and
    # brain call is built exactly like this. It must keep the card's thinking set, the
    # level the fleet's shim runs at, the reasoning headroom and the timeout floor.
    monkeypatch.delenv("LLM_THINKING_MODELS", raising=False)
    monkeypatch.setattr(litellm_mod.content_cfg, "request_timeout", 180.0)
    monkeypatch.setattr(litellm_mod.content_cfg, "max_tokens", 4096)
    thinking_low = {"chat_template_kwargs": {"enable_thinking": True}, "reasoning_effort": "low"}
    for name in (SHIMMED_FLASH, SHIMMED_FLASH + "-long"):
        body, tokens = thinking_policy(name, 8000)
        writer = get_litellm_llm(name, temperature=0.8, max_tokens=tokens, extra_body=body)
        brain = get_litellm_llm(name, **agentic_thinking_kwargs(name))
        for llm in (writer, brain):
            assert _sent(llm) == {**THINKING_SET, "presence_penalty": None}, name
            assert llm.extra_body == thinking_low, name
            assert llm.request_timeout == litellm_mod.THINKING_MIN_TIMEOUT_S, name
        assert writer.max_tokens == 8000 + litellm_mod.THINKING_REASONING_TOKENS, name
        assert brain.max_tokens == 4096 + litellm_mod.THINKING_REASONING_TOKENS, name
