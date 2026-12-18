"""The DeepSeek writer and the Qwen4 judge (Graham, 2026-12-17).

Content GENERATION (research brain, writer, banter, gags) moves to the
abliterated DeepSeek V4.1 Flash 1214 on the M3's mlx-serve (translations too, until
2026-12-18, when they moved back to the DGX Qwen4: tests/test_translate_on_dgx.py); VALIDATION (both judges) moves
to the stock Qwen4 on the DGX, with the M3's stock Qwen4 as the judges' in-app fallback.
The judge is never the DeepSeek route, nor any abliterated build.

DeepSeek's contract (model card; fleet research #319, ``docs/research/dsv41-reasoning-effort.md``):
temperature 1.0 and top_p 1.0, never 0; ``reasoning_effort`` only as a WORD (mlx-serve
ignores an integer and thinks at its default instead); ``max_tokens`` omitted or at least
32,768, or the reasoning eats the answer.
"""

import pytest

from content_pipeline.providers import litellm as litellm_mod
from content_pipeline.providers.litellm import (
    DEEPSEEK_MIN_MAX_TOKENS,
    DEEPSEEK_SAMPLING,
    LONG_MIN_TIMEOUT_S,
    THINKING_REASONING_TOKENS,
    is_abliterated_route,
    is_deepseek_route,
    is_qwen4_route,
    refuse_abliterated_judge,
    request_timeout_for,
    sampling_for,
    thinking_models,
    thinking_policy,
)

DS = "m3/mlxserve/deepseek-v4.1-flash-1214-unc"
DS_LONG = DS + "-long"
STOCK_DGX_LOW = "dgx/vllm/qwen4-35b-a3b-nvfp4-low"
STOCK_M3_LOW = "m3/llamacpp/qwen4-35b-a3b-q8kxl-low"
OLD_UNC = "m3/mlxserve/qwen4-35b-a3b-unc-8bit"
_ROUTE_VARS = ("WRITE_MODEL", "BRAIN_MODEL", "TRANSLATE_MODEL", "TRANSLATE_FALLBACK_MODEL",
               "JUDGE_MODEL",
               "JUDGE_FALLBACK_MODEL", "FALLBACK_TEXT_MODEL", "LLM_THINKING_MODELS")


@pytest.fixture(autouse=True)
def _code_defaults(monkeypatch):
    # Check the CODE's defaults, whatever host the suite runs on.
    for var in _ROUTE_VARS:
        monkeypatch.delenv(var, raising=False)


def _cfg():
    from content_pipeline.content_config import ContentConfig
    return ContentConfig()


# ── Who does what ────────────────────────────────────────────────────────────
def test_deepseek_writes_and_researches_but_no_longer_translates():
    cfg = _cfg()
    assert cfg.write_model == cfg.brain_model == DS
    # 2026-12-18: translations moved to the DGX Qwen4 (tests/test_translate_on_dgx.py).
    assert not is_deepseek_route(cfg.translate_model)
    assert not is_deepseek_route(cfg.translate_fallback_model)
    # The writer's in-app net stays the stock DGX Qwen4 (the proxy falls DeepSeek back
    # to the same route).
    assert cfg.fallback_text_model == STOCK_DGX_LOW


def test_the_judge_is_the_dgx_qwen4_and_its_fallback_the_m3_qwen4():
    cfg = _cfg()
    assert cfg.judge_model == STOCK_DGX_LOW
    assert cfg.judge_fallback_model == STOCK_M3_LOW
    for judge in (cfg.judge_model, cfg.judge_fallback_model):
        assert is_qwen4_route(judge)
        assert not is_deepseek_route(judge)
        assert not is_abliterated_route(judge)


def test_the_judges_fallback_is_its_own_setting(monkeypatch):
    # It no longer follows FALLBACK_TEXT_MODEL: that is the judge itself now.
    monkeypatch.setenv("FALLBACK_TEXT_MODEL", "dgx/vllm/qwen4-35b-a3b-nvfp4-high")
    assert _cfg().judge_fallback_model == STOCK_M3_LOW
    monkeypatch.setenv("JUDGE_FALLBACK_MODEL", "dgx/vllm/qwen4-35b-a3b-nvfp4-high")
    assert _cfg().judge_fallback_model == "dgx/vllm/qwen4-35b-a3b-nvfp4-high"


def test_no_default_names_a_retired_route():
    cfg = _cfg()
    routes = {cfg.write_model, cfg.brain_model, cfg.translate_model,
              cfg.translate_fallback_model, cfg.judge_model,
              cfg.judge_fallback_model, cfg.fallback_text_model, *thinking_models()}
    assert not [r for r in routes if "qwen3.8" in r or r.startswith(OLD_UNC)]


# ── DeepSeek's request contract ───────────────────────────────────────────────
@pytest.mark.parametrize("name", [DS, DS_LONG])
def test_every_deepseek_name_is_a_thinking_route_asked_in_words(name):
    body, _ = thinking_policy(name, 100)
    assert body["chat_template_kwargs"] == {"enable_thinking": True}
    assert body["reasoning_effort"] in ("low", "high", "xhigh")
    assert isinstance(body["reasoning_effort"], str)


def test_deepseek_bare_names_think_low_the_level_the_writer_ran_at():
    assert thinking_policy(DS, 100)[0]["reasoning_effort"] == "low"
    assert thinking_policy(DS_LONG, 100)[0]["reasoning_effort"] == "low"


def test_deepseek_max_tokens_is_never_below_the_floor():
    assert DEEPSEEK_MIN_MAX_TOKENS >= 32768
    assert thinking_policy(DS, 100)[1] == DEEPSEEK_MIN_MAX_TOKENS
    big = DEEPSEEK_MIN_MAX_TOKENS + 5000
    assert thinking_policy(DS, big)[1] == big + THINKING_REASONING_TOKENS
    # A call that builds the client directly gets the floor too.
    assert litellm_mod.get_litellm_llm(DS, max_tokens=512).max_tokens >= DEEPSEEK_MIN_MAX_TOKENS
    assert litellm_mod.get_litellm_llm(DS).max_tokens >= DEEPSEEK_MIN_MAX_TOKENS


def test_deepseek_takes_the_card_sampling_never_temperature_zero():
    assert DEEPSEEK_SAMPLING == {"temperature": 1.0, "top_p": 1.0}
    for name in (DS, DS_LONG):
        for thinking in (True, False):
            assert sampling_for(name, thinking=thinking, temperature=0) == DEEPSEEK_SAMPLING
    llm = litellm_mod.get_litellm_llm(DS, temperature=0)  # construction only
    assert llm.temperature == 1.0
    assert llm.top_p == 1.0


def test_deepseek_is_not_qwen4():
    assert not is_qwen4_route(DS)
    assert is_deepseek_route(DS) and is_deepseek_route(DS_LONG)


def test_a_long_route_waits_as_long_as_the_proxy_and_is_not_retried():
    assert request_timeout_for(DS_LONG) >= LONG_MIN_TIMEOUT_S >= 1800
    llm = litellm_mod.get_litellm_llm(DS_LONG)
    assert llm.request_timeout >= LONG_MIN_TIMEOUT_S
    assert llm.max_retries == 0
    # A short route keeps its retries and the ordinary thinking floor.
    assert litellm_mod.get_litellm_llm(DS).max_retries == 2
    assert request_timeout_for(DS) < LONG_MIN_TIMEOUT_S


# ── An env-pinned DeepSeek translator still gets DeepSeek's contract ─────────
def test_a_deepseek_translate_model_gets_its_floor_and_the_translators_net(monkeypatch):
    # TRANSLATE_MODEL=<DeepSeek -long> in the env is still a valid override; it takes
    # DeepSeek's max_tokens floor and falls back to the translator's own net.
    from content_pipeline.generate import translate, writer

    monkeypatch.setattr(writer.content_cfg, "translate_model", DS_LONG)
    calls = []

    class _LLM:
        def __init__(self, model):
            self.model = model

        def invoke(self, prompt):
            if self.model == DS_LONG:
                raise RuntimeError("unloaded")
            return type("R", (), {"content": "hallo"})()

    def _factory(model, **kwargs):
        calls.append((model, kwargs))
        return _LLM(model)

    monkeypatch.setattr(litellm_mod, "get_litellm_llm", _factory)
    assert translate._default_translate("p") == "hallo"
    assert [m for m, _ in calls] == [DS_LONG, writer.content_cfg.translate_fallback_model]
    assert calls[0][1]["max_tokens"] >= DEEPSEEK_MIN_MAX_TOKENS


def test_the_translated_by_stamp_names_the_translate_model(monkeypatch):
    from content_pipeline.generate import translate

    monkeypatch.setattr(translate.content_cfg, "translate_model", DS_LONG)
    paper = {"edition": {}, "ai": {"headliner": {}, "subarticles": [], "shorts": []}, "fun": []}
    out = translate.translate_paper(paper, "de", generate=lambda prompt: "")
    assert out["edition"]["translated_by"] == DS_LONG


# ── The judge is never abliterated ───────────────────────────────────────────
@pytest.mark.parametrize("route", [DS, DS_LONG, OLD_UNC])
def test_an_abliterated_route_is_refused_as_a_judge(route):
    assert is_abliterated_route(route)
    with pytest.raises(ValueError):
        refuse_abliterated_judge(route)
    refuse_abliterated_judge(STOCK_DGX_LOW)  # a stock route passes
    assert not is_abliterated_route("m3/mlx/bert-base-uncased")  # -unc only as a segment
    assert is_abliterated_route("deepseek-v4.1-flash-1214-abliterated-mlxserve-lossless")


def test_the_rubric_judge_refuses_deepseek_and_the_fallback_grades(monkeypatch):
    from content_pipeline.agent import rubric_review

    asked = []

    def _factory(model, **kwargs):
        asked.append(model)
        raise RuntimeError("stop at the client")

    monkeypatch.setattr(rubric_review, "get_litellm_llm", _factory)
    verdict = rubric_review.grade_edition({"ai": {}, "fun": [], "edition": {}},
                                          judge_model=DS, fallback_model=STOCK_M3_LOW)
    # DeepSeek was never built as a client; the fallback was asked.
    assert DS not in asked
    assert verdict["judge_model"] == STOCK_M3_LOW


def test_the_article_judge_refuses_deepseek(monkeypatch):
    from content_pipeline.agent import article_review

    asked = []

    class _LLM:
        def invoke(self, prompt):
            return type("R", (), {"content": '{"fabricated": []}'})()

    monkeypatch.setattr(article_review, "get_litellm_llm",
                        lambda model, **kw: asked.append(model) or _LLM())
    out = article_review.grade_articles({"ai": {}, "fun": []},
                                        judge_model=DS, fallback_model=STOCK_M3_LOW)
    assert asked == [STOCK_M3_LOW]
    assert out["judge_model"] == STOCK_M3_LOW
