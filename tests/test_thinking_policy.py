"""Per-route thinking policy (2026-11-03; Qwen4 route names 2026-12-05).

Flash-Next (dgx/vllm/qwen3.8-flash-next-fp4) dropped digits from identifiers with
thinking OFF ("CVE-2026-20002" → "CVE-20002", 3/3) and was right 3/3 at low-effort
thinking. These pin that the policy turns thinking on ONLY for the thinking routes
(now the Qwen4 primaries, plus Flash-Next's retired name while the fleet still answers
it), that the level follows a pinned route NAME, and that every writer / translate /
judge / brain call site routes through it.

Since 2026-12-09 the writer is the ABLITERATED Qwen4 on the M3 (Graham: "Use abliterated
models for craicgpt demo content generation"; "Craicgpt should be on the abliterated model"),
whose name pins no level, and so is the research brain; the stock Qwen4 `-low` is the writer's
one net; the judge is Qwen3.8-27B, and when it is unavailable the original model validates:
the stock Qwen4 `-low` (Graham, 2026-12-09: "coder-next is not required . If the judge is
unavailable then use the original model to validate").
"""

import pytest

from content_pipeline.providers import litellm as litellm_mod
from content_pipeline.providers.litellm import (
    THINKING_MIN_TIMEOUT_S,
    THINKING_REASONING_TOKENS,
    agentic_thinking_kwargs,
    request_timeout_for,
    thinking_policy,
)

# The default writer + brain route: the thinking route every call site is checked against.
WRITER = "m3/mlxserve/qwen4-35b-a3b-unc-8bit"
# The stock Qwen4 on the DGX: the writer's fallback.
STOCK_LOW = "dgx/vllm/qwen4-35b-a3b-nvfp4-low"
JUDGE = "m3/mlx/qwen3.8-27b-8bit"
# When the judge is unavailable the ORIGINAL model validates: the stock Qwen4, never the
# abliterated build.
JUDGE_FALLBACK = STOCK_LOW
RETIRED_JUDGE = "m3/mlx/qwen3-coder-next-4bit"
RETIRED_FLASH = "dgx/vllm/qwen3.8-flash-next-fp4"
QWEN4_BASES = ("dgx/vllm/qwen4-35b-a3b-nvfp4", "m3/llamacpp/qwen4-35b-a3b-q8kxl")
OTHER = JUDGE  # any non-Qwen4 route
ON = {"chat_template_kwargs": {"enable_thinking": True}, "reasoning_effort": "low"}
ON_HIGH = {"chat_template_kwargs": {"enable_thinking": True}, "reasoning_effort": "high"}
OFF = {"chat_template_kwargs": {"enable_thinking": False}}


@pytest.fixture(autouse=True)
def _default_policy(monkeypatch):
    monkeypatch.delenv("LLM_THINKING_MODELS", raising=False)


class _Resp:
    def __init__(self, content):
        self.content = content


def _capture(monkeypatch, reply):
    calls = []

    class _LLM:
        def invoke(self, prompt):
            return _Resp(reply)

    def _factory(model, **kwargs):
        calls.append((model, kwargs))
        return _LLM()

    monkeypatch.setattr(litellm_mod, "get_litellm_llm", _factory)
    return calls


def test_the_writer_route_thinks_low_with_room_for_the_reasoning():
    body, tokens = thinking_policy(WRITER, 6000)
    assert body == ON
    assert tokens == 6000 + THINKING_REASONING_TOKENS
    assert thinking_policy(WRITER + "-long", 10)[0] == ON


def test_the_default_writer_and_brain_are_thinking_routes(monkeypatch):
    # The headroom and the longer timeout hang off the route NAME. A default that is
    # not in the default thinking set would lose both without any error. The env is
    # cleared so this checks the code's defaults, whatever host it runs on.
    from content_pipeline.content_config import ContentConfig

    monkeypatch.delenv("WRITE_MODEL", raising=False)
    monkeypatch.delenv("BRAIN_MODEL", raising=False)
    from content_pipeline.providers.litellm import thinking_models

    cfg = ContentConfig()
    assert cfg.write_model == cfg.brain_model == WRITER
    assert cfg.write_model in thinking_models()
    assert cfg.brain_model in thinking_models()


def test_the_abliterated_writer_is_asked_to_think_low_and_takes_the_card_sampling():
    # Its name pins no level and its thinking is OFF unless asked (fleet catalog), so
    # it must be in the thinking set to get the level the stock `-low` route ran at.
    from content_pipeline.providers.litellm import is_qwen4_route

    assert thinking_policy(WRITER, 10) == (ON, 10 + THINKING_REASONING_TOKENS)
    assert thinking_policy(WRITER + "-long", 10)[0] == ON
    assert request_timeout_for(WRITER) >= THINKING_MIN_TIMEOUT_S
    assert is_qwen4_route(WRITER)


def test_the_judge_is_the_27b_and_the_original_model_validates_when_it_is_down(monkeypatch):
    # The judge is independent of the writer (not Qwen4). When it is unavailable the
    # original model validates: the stock Qwen4 the writer falls back to, never the
    # abliterated build, and never the retired coder-next.
    from content_pipeline.content_config import ContentConfig
    from content_pipeline.providers.litellm import is_qwen4_route

    for var in ("WRITE_MODEL", "BRAIN_MODEL", "JUDGE_MODEL", "FALLBACK_TEXT_MODEL",
                "JUDGE_FALLBACK_MODEL"):
        monkeypatch.delenv(var, raising=False)
    cfg = ContentConfig()
    assert cfg.judge_model == JUDGE
    assert not is_qwen4_route(cfg.judge_model)
    assert cfg.judge_fallback_model == JUDGE_FALLBACK == cfg.fallback_text_model
    assert cfg.judge_fallback_model != cfg.write_model
    assert RETIRED_JUDGE not in (cfg.judge_model, cfg.judge_fallback_model)


def test_the_judges_fallback_follows_the_writers_fallback_unless_set_on_its_own(monkeypatch):
    # "The original model" is one route, the stock Qwen4 the writer falls back to: moving
    # FALLBACK_TEXT_MODEL moves the judges' fallback with it; JUDGE_FALLBACK_MODEL overrides.
    from content_pipeline.content_config import ContentConfig

    monkeypatch.delenv("JUDGE_FALLBACK_MODEL", raising=False)
    monkeypatch.setenv("FALLBACK_TEXT_MODEL", "m3/llamacpp/qwen4-35b-a3b-q8kxl-low")
    assert ContentConfig().judge_fallback_model == "m3/llamacpp/qwen4-35b-a3b-q8kxl-low"
    monkeypatch.setenv("JUDGE_FALLBACK_MODEL", "dgx/vllm/qwen4-35b-a3b-nvfp4-low")
    assert ContentConfig().judge_fallback_model == "dgx/vllm/qwen4-35b-a3b-nvfp4-low"


def test_both_judges_fall_back_to_the_judges_fallback(monkeypatch):
    from content_pipeline.agent import article_review, rubric_review

    seen = []

    def _fake_run_with_fallback(fn, *, local_model, fallback_model, validate=None):
        seen.append(fallback_model)
        raise RuntimeError("stop here")

    monkeypatch.setattr(article_review, "run_with_fallback", _fake_run_with_fallback)
    article_review.grade_articles({"ai": {}, "fun": []})
    assert seen == [article_review.content_cfg.judge_fallback_model]

    calls = []
    monkeypatch.setattr(rubric_review, "_grade_once",
                        lambda model, view: calls.append(model) or {"result": "grader_error"})
    rubric_review.grade_edition({"ai": {}, "fun": [], "edition": {}})
    assert calls == [rubric_review.content_cfg.judge_model,
                     rubric_review.content_cfg.judge_fallback_model]


def test_every_qwen4_route_name_is_a_thinking_route():
    # Base, -high, -low, each with its -long twin, on both boxes: whichever name an env
    # file picks, it gets the reasoning headroom and the >= 360 s timeout.
    for base in QWEN4_BASES:
        for level in ("", "-high", "-low"):
            for envelope in ("", "-long"):
                name = f"{base}{level}{envelope}"
                body, tokens = thinking_policy(name, 100)
                assert body["chat_template_kwargs"] == {"enable_thinking": True}, name
                assert tokens == 100 + THINKING_REASONING_TOKENS, name
                assert request_timeout_for(name) >= THINKING_MIN_TIMEOUT_S, name


def test_the_level_follows_a_pinned_route_name():
    # On a pinned name the fleet proxy drops chat_template_kwargs and the name decides
    # the level, but a top-level reasoning_effort would still override it: so the one
    # we send must never contradict the name. Un-pinned names keep this repo's "low".
    for base in QWEN4_BASES:
        assert thinking_policy(f"{base}-high", 10)[0] == ON_HIGH
        assert thinking_policy(f"{base}-high-long", 10)[0] == ON_HIGH
        assert thinking_policy(f"{base}-low", 10)[0] == ON
        assert thinking_policy(f"{base}-low-long", 10)[0] == ON
        assert thinking_policy(base, 10)[0] == ON
        assert thinking_policy(f"{base}-long", 10)[0] == ON


def test_brain_on_the_high_route_is_one_env_line(monkeypatch):
    # BRAIN_MODEL=…-high is the documented switch for the multi-turn research agent.
    # The env line is the ONLY input here: the config reads it, and build_brain() is
    # called with no argument, as run_edition calls it.
    from content_pipeline.agent import editor_in_chief
    from content_pipeline.content_config import ContentConfig

    high = "dgx/vllm/qwen4-35b-a3b-nvfp4-high"
    monkeypatch.setenv("BRAIN_MODEL", high)
    monkeypatch.setattr(editor_in_chief, "content_cfg", ContentConfig())
    calls = []
    monkeypatch.setattr(editor_in_chief, "get_litellm_llm",
                        lambda model, **kw: calls.append((model, kw)))
    editor_in_chief.build_brain()
    assert calls[0][0] == high
    assert calls[0][1]["extra_body"] == ON_HIGH
    assert calls[0][1]["max_tokens"] > THINKING_REASONING_TOKENS


def test_retired_flash_next_name_still_thinks_low_while_the_fleet_answers_it():
    # TRANSITIONAL. /etc/craicgpt.env on .75 sets the route itself and every task pulls
    # this branch before it runs, so the code lands before the env moves. The fleet
    # answers the old name from Qwen4 at low; it keeps its headroom and timeout until then.
    assert thinking_policy(RETIRED_FLASH, 10) == (ON, 10 + THINKING_REASONING_TOKENS)
    assert thinking_policy(RETIRED_FLASH + "-long", 10)[0] == ON
    assert request_timeout_for(RETIRED_FLASH) >= THINKING_MIN_TIMEOUT_S


def test_other_routes_keep_thinking_off():
    body, tokens = thinking_policy(OTHER, 6000)
    assert body == OFF
    assert tokens == 6000


def test_env_override(monkeypatch):
    monkeypatch.setenv("LLM_THINKING_MODELS", "")
    assert thinking_policy(WRITER, 100) == (OFF, 100)
    monkeypatch.setenv("LLM_THINKING_MODELS", f" {OTHER} ,")
    assert thinking_policy(OTHER, 100)[0] == ON
    assert thinking_policy(WRITER, 100)[0] == OFF


def test_agent_loops_untouched_on_other_routes_low_effort_on_the_writer_route():
    # Brain + rubric judge never sent a thinking flag: a non-thinking route keeps that.
    assert agentic_thinking_kwargs(OTHER) == {}
    kw = agentic_thinking_kwargs(WRITER)
    assert kw["extra_body"] == ON
    assert kw["max_tokens"] > THINKING_REASONING_TOKENS


def test_thinking_route_gets_a_longer_client_timeout():
    from content_pipeline.content_config import content_cfg

    assert request_timeout_for(OTHER) == content_cfg.request_timeout
    assert request_timeout_for(WRITER) >= THINKING_MIN_TIMEOUT_S
    llm = litellm_mod.get_litellm_llm(WRITER)  # construction only — no network I/O
    assert llm.request_timeout >= THINKING_MIN_TIMEOUT_S


def test_writer_json_call_uses_the_policy_and_keeps_json_schema(monkeypatch):
    from content_pipeline.generate import writer

    monkeypatch.setattr(writer.content_cfg, "write_model", WRITER)
    calls = _capture(monkeypatch, '{"title": "T", "body": "B"}')
    writer._default_generate("p", schema=writer.SCHEMA_ARTICLE, max_tokens=8000)
    model, kw = calls[0]
    assert model == WRITER
    assert kw["extra_body"]["chat_template_kwargs"] == ON["chat_template_kwargs"]
    assert kw["extra_body"]["reasoning_effort"] == "low"
    assert kw["extra_body"]["response_format"]["type"] == "json_schema"
    assert kw["max_tokens"] == 8000 + THINKING_REASONING_TOKENS


def test_writer_off_route_unchanged(monkeypatch):
    from content_pipeline.generate import writer

    monkeypatch.setattr(writer.content_cfg, "write_model", OTHER)
    calls = _capture(monkeypatch, '{"title": "T", "body": "B"}')
    writer._default_generate("p", max_tokens=8000)
    _, kw = calls[0]
    assert kw["extra_body"] == OFF
    assert kw["max_tokens"] == 8000


def test_translate_text_call_uses_the_policy(monkeypatch):
    from content_pipeline.generate import translate, writer

    monkeypatch.setattr(writer.content_cfg, "write_model", WRITER)
    calls = _capture(monkeypatch, "hallo")
    assert translate._default_translate("p") == "hallo"
    model, kw = calls[0]
    assert model == WRITER
    assert kw["extra_body"] == ON
    assert kw["max_tokens"] == translate._TRANSLATE_MAX_TOKENS + THINKING_REASONING_TOKENS


def test_article_judge_uses_the_policy(monkeypatch):
    from content_pipeline.agent import article_review

    calls = []

    class _LLM:
        def invoke(self, prompt):
            return _Resp('{"fabricated": []}')

    def _factory(model, **kwargs):
        calls.append((model, kwargs))
        return _LLM()

    monkeypatch.setattr(article_review, "get_litellm_llm", _factory)
    article_review._grade_articles_once(WRITER, "view")
    article_review._grade_articles_once(OTHER, "view")
    assert calls[0][1]["extra_body"] == ON
    assert calls[1][1]["extra_body"] == OFF


def test_brain_on_the_default_route_thinks_low(monkeypatch):
    from content_pipeline.agent import editor_in_chief

    calls = []
    monkeypatch.setattr(editor_in_chief, "get_litellm_llm",
                        lambda model, **kw: calls.append((model, kw)))
    editor_in_chief.build_brain(WRITER)
    editor_in_chief.build_brain(OTHER)
    assert calls[0][1]["extra_body"] == ON
    assert calls[1][1] == {}


def test_the_generated_by_stamp_names_the_writer_not_the_brain(monkeypatch):
    # Every published word is written by write_model; the brain only researches. With the
    # two on different routes, a stamp from the brain would name a model that wrote nothing.
    from content_pipeline.agent import editor_in_chief

    monkeypatch.setattr(editor_in_chief.content_cfg, "write_model", WRITER)
    monkeypatch.setattr(editor_in_chief.content_cfg, "brain_model", STOCK_LOW)
    ai = {"headliner": {}, "subarticles": [{}], "shorts": [{}]}
    fun, brief = [{}], {"body": "the brief"}  # an empty (failed) brief is left unstamped
    editor_in_chief._stamp_attribution(ai, fun, text_model=None, image_model="img",
                                       extras=[brief])
    stamped = [ai["headliner"], *ai["subarticles"], *ai["shorts"], *fun, brief]
    assert {item["_text_model"] for item in stamped} == {WRITER}
