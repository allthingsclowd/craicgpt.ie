"""
content_pipeline/content_config.py
==================================
Configuration for the **daily content engine** (the fun-news + AI-landscape
paper), kept deliberately separate from the legacy comparator config in
``config.py``.

TUTORIAL: One integration point, many models
---------------------------------------------
Everything routes through the grazlab **LiteLLM proxy**, which speaks the
OpenAI wire format for both chat *and* image generation. So the whole fleet —
the abliterated DeepSeek V4.1 Flash researching and writing on the M3, stock Qwen4 on the
DGX Spark judging (and catching the writer), the M3's stock Qwen4 behind the judge,
Qwen-Image 2.1 (+ its Turbo) for images — is reachable by changing a single ``model``
string. We never hard-code an engine URL; we name a route and let LiteLLM place it
on the right box.

There is **no frontier route** on the proxy — every fallback here is local,
cross-box. See ``fallback_text_model`` below.

All values are environment-driven (12-factor). Defaults match the current
grazlab catalog so a bare ``source .env`` Just Works on the homelab.
"""

import logging
import os
from dataclasses import dataclass, field

# The stock Qwen4 at low on the DGX: the JUDGE since 2026-12-17 (Graham: generation on the
# abliterated DeepSeek, validation on Qwen4) and the writer's net. One literal, so the two
# cannot drift.
_STOCK_QWEN4_LOW = "dgx/vllm/qwen4-35b-a3b-nvfp4-low"
# The judges' in-app fallback: the same stock Qwen4 on the M3's llama.cpp, the other box.
_STOCK_QWEN4_M3_LOW = "m3/llamacpp/qwen4-35b-a3b-q8kxl-low"
# The writer and the research brain since 2026-12-17: the abliterated DeepSeek V4.1 Flash
# 1214 on the M3's mlx-serve (:8094). Its `-long` twin ran the translations on
# 2026-12-17/18 only (translate_model).
_DEEPSEEK_WRITER = "m3/mlxserve/deepseek-v4.1-flash-1214-unc"
# The translator since 2026-12-18 and its cross-box net: the stock Qwen4 at low on the
# proxy's 1800 s `-long` envelope, the DGX first, then the M3.
_STOCK_QWEN4_LOW_LONG = f"{_STOCK_QWEN4_LOW}-long"
_STOCK_QWEN4_M3_LOW_LONG = f"{_STOCK_QWEN4_M3_LOW}-long"


def _clamped_int(name: str, default: int, low: int, high: int) -> int:
    """An integer env setting clamped to ``low..high``; unset or not a whole number gives
    ``default``."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logging.getLogger(__name__).warning(
            "[config] %s is not a whole number; using the default %s", name, default)
        return default
    return max(low, min(high, value))


# A real browser User-Agent. Searching / fetching / validating links from a bot
# UA ("CraicGPT/1.0") gets blocked or 429'd from the datacenter IP; present as a
# normal browser instead. (The 2026-06-04 hallucination traced back to 429s.)
WEB_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


@dataclass
class ContentConfig:
    """Model routes and endpoints for the daily content engine."""

    # ── LiteLLM proxy (single integration point) ──────────────────────────────
    # Public HTTPS, no auth required (LiteLLM accepts a dummy key).
    litellm_base_url: str = field(
        default_factory=lambda: os.getenv(
            "LITELLM_BASE_URL", "https://llm.grazlab.thescriptingpaddy.com/v1"
        )
    )
    litellm_api_key: str = field(
        default_factory=lambda: os.getenv("LITELLM_API_KEY", "sk-no-key-required")
    )

    # ── Model routes (names from grazlab catalog/models.yaml) ─────────────────
    # ⚠️ These defaults MUST name routes the proxy actually serves. `dgx/vllm/
    # qwen3.6-35b-a3b-fp8` sat here after the DGX was re-deployed onto Qwen3.8, and
    # because production overrides both in /etc/craicgpt.env the staleness was
    # invisible there — it only showed up as tests/test_run_edition.py HANGING on a
    # live call to a route that no longer exists. Check them against
    # `GET /v1/models` when the fleet changes; a dead route here does not fail fast.
    #
    # The *writing* model — generates the article prose (and the banter, the brief, the
    # About page, the image gags; translations ran on its `-long` twin until 2026-12-18 and run
    # on the stock DGX Qwen4 now, translate_model).
    #
    # UPDATE 2026-12-17 (Graham): generation moves to the ABLITERATED DeepSeek V4.1 Flash
    # 1214 on the M3's mlx-serve (:8094), validation to the stock Qwen4 on the DGX. History:
    # the abliterated Qwen4 (m3/mlxserve/qwen4-35b-a3b-unc-8bit) wrote from 2026-12-09 (Graham:
    # "Use abliterated models for craicgpt demo content generation") until its route was
    # switched off on 2026-12-17; the stock DGX Qwen4 `-low` before that.
    #
    # THE ROUTE (fleet research #319, docs/research/dsv41-reasoning-effort.md):
    #   - its bare name pins no level; thinking_policy asks it for `low` (mlx-serve maps the
    #     word to a budget of 50; an INTEGER effort is ignored there, so only words are sent).
    #   - sampling is the card's, temperature 1.0 and top_p 1.0, never 0
    #     (providers/litellm.sampling_for, by route name).
    #   - max_tokens is floored at 32,768 (providers/litellm.DEEPSEEK_MIN_MAX_TOKENS): a small
    #     cap returns reasoning with no answer.
    #   - the proxy falls it back to the stock DGX Qwen4 `-low` (read
    #     `x-litellm-attempted-fallbacks`); FALLBACK_TEXT_MODEL is the same route in-app.
    #   - keyless for now: any LAN machine can unload it. The writer then crosses to the DGX.
    #   - on the M3, so an image render slows it.
    #   Smoke test 2026-12-17, direct to :8094 at `low`: a json_schema article in 6.5 s and a
    #   structured two-tool call in 2.5 s.
    #
    # A route named here must also be in providers/litellm.py's thinking set
    # (LLM_THINKING_MODELS), or it loses its reasoning headroom and its longer timeout
    # (tests/test_thinking_policy.py checks these defaults, with the env cleared).
    write_model: str = field(
        default_factory=lambda: os.getenv("WRITE_MODEL", _DEEPSEEK_WRITER)
    )
    # The TRANSLATOR — the long job: a whole edition section in one call, five languages a
    # morning, on the proxy's 1800 s, no-retry `-long` envelope (the client waits as long
    # and does not retry: providers/litellm.LONG_MIN_TIMEOUT_S). `translated_by` names it.
    #
    # UPDATE 2026-12-18 (Graham): "move the translations onto the dgx, I did not
    # investigate if Deepseek had the multi language capability". On the DeepSeek writer's
    # `-long` twin each language took 19-40 min, one at a time; the 2026-12-18 run hit the
    # generate subprocess's 3 h cap with only de and es done. The translator is the stock
    # Qwen4 on the DGX at low again. It is the judge's model, but the judge reads only the
    # English edition, so nothing marks its own homework. Qwen4's Chinese-word leak
    # (QwenLM/Qwen4#15) is flagged per translation by cli._flag_translation_leaks.
    translate_model: str = field(
        default_factory=lambda: os.getenv("TRANSLATE_MODEL", _STOCK_QWEN4_LOW_LONG)
    )
    # The translator's ONE in-app fallback: the same stock Qwen4 on the M3's llama.cpp, the
    # other box (a fallback crosses boxes, fleet #209), on its own `-long` envelope. Not
    # FALLBACK_TEXT_MODEL: that is the DGX Qwen4, the translator's own box. Never DeepSeek,
    # never an abliterated build.
    translate_fallback_model: str = field(
        default_factory=lambda: os.getenv("TRANSLATE_FALLBACK_MODEL", _STOCK_QWEN4_M3_LOW_LONG)
    )
    # The *research brain* — drives the agentic websearch/curation tool loop: it picks and
    # checks the stories (write_model writes them, and the "generated by" stamp names
    # write_model). Since 2026-12-17 it is the same abliterated DeepSeek as the writer.
    #
    # NO IN-APP NET: an agent loop has no in-app fallback. The proxy falls the route back to
    # the stock DGX Qwen4 `-low`; past that, a failed route ends the research phase with what
    # the VFS holds so far. The stock way back is one env line:
    # BRAIN_MODEL=dgx/vllm/qwen4-35b-a3b-nvfp4-low (`-high` for the higher level).
    brain_model: str = field(
        default_factory=lambda: os.getenv("BRAIN_MODEL", _DEEPSEEK_WRITER)
    )

    # The image routes — Qwen-Image 2.1 and its 8-step Turbo sibling, both ComfyUI on the
    # M3 behind the shim, chosen 2026-11-02 by the bake-off in grazlab-llm-fleet #221:
    #
    #                        stalls   captions exact   four styles   1024² render
    #   FLUX.2 [dev]          2/5      4/4              yes           ~420 s + 93 GB set
    #   Qwen-Image 2.1 (40)   0/4      4/4              yes           148-175 s
    #   2.1 Turbo (8)         0/8      7/8              yes            34-41 s
    #
    # The two share one text encoder and VAE (~46 GB together), so crossing from one to the
    # other costs NO model-set reload — the 93 GB FLUX<->qwen swap that starved the M3 on
    # 10-28 and 11-02 (fleet #219) is gone from craicgpt's path.
    #
    # Two route pairs, chosen per RENDER TIER (image_styles.RenderSpec.model):
    #   hero + standard (the leads, the fun desk): IMAGE_MODEL, then IMAGE_FALLBACK_MODEL
    #   thumbnail (the 10 AI shorts, 768², 5 words): IMAGE_THUMBNAIL_MODEL (Turbo) first,
    #     then IMAGE_THUMBNAIL_FALLBACK_MODEL (2.1) — Graham's call, 2026-11-02.
    #
    # The fallback is PER IMAGE (Graham, fleet #222): a failed or timed-out render is
    # re-done on the other model for that one image, and `_image_model` records the route
    # that actually drew it. review.validate_paper still REQUIRES an image on the headliner
    # and every fun story, so a picture lost on both routes still holds the edition.
    #
    # The shim honours `steps`, `seed`, `size` and `negative_prompt` and NOTHING else — an
    # unsupported or misspelled parameter is silently ignored and you get a full-cost image
    # back with HTTP 200. Verify any speed-up by wall-clock, never by a successful response.
    # Sizes must be multiples of 32 on the 2.1 routes (16 elsewhere).
    image_model: str = field(
        default_factory=lambda: os.getenv("IMAGE_MODEL", "m3/comfy/qwen-image-2.1")
    )
    image_fallback_model: str = field(
        default_factory=lambda: os.getenv(
            "IMAGE_FALLBACK_MODEL", "m3/comfy/qwen-image-2.1-turbo"
        )
    )
    image_thumbnail_model: str = field(
        default_factory=lambda: os.getenv(
            "IMAGE_THUMBNAIL_MODEL", "m3/comfy/qwen-image-2.1-turbo"
        )
    )
    image_thumbnail_fallback_model: str = field(
        default_factory=lambda: os.getenv(
            "IMAGE_THUMBNAIL_FALLBACK_MODEL", "m3/comfy/qwen-image-2.1"
        )
    )
    # The PER-IMAGE deadline: each attempt waits max(factor x the route's est_seconds,
    # floor), not the 1800 s client ceiling. Before #154 a stuck render cost 30 min on the
    # primary and 30 more on the fallback, one image at a time (fleet #217). The floor
    # covers a cold model load; the factor covers a contended GPU (#218 saw 2.1 take up to
    # 485 s at 40 steps while other jobs shared it — that one would now cross to Turbo).
    image_deadline_factor: float = field(
        default_factory=lambda: float(os.getenv("IMAGE_DEADLINE_FACTOR", "2.5"))
    )
    image_deadline_floor_s: float = field(
        default_factory=lambda: float(os.getenv("IMAGE_DEADLINE_FLOOR_S", "240"))
    )
    # ── Memory pre-flight before the image stage (fleet #219 / #222) ──────────
    # The 11-02 and 10-28 "stalls" were model loads hanging under unified-memory
    # starvation. Before the first render we read the shim's /health; while it looks sick
    # we wait briefly, then page `decision_needed` once and proceed anyway (a SAFE
    # decision — the run never blocks on it). See generate/image_preflight.py.
    image_shim_health_url: str = field(
        default_factory=lambda: os.getenv(
            "IMAGE_SHIM_HEALTH_URL", "http://192.168.50.206:8084/health"
        )
    )
    # ~46 GB Qwen 2.1 set + the 40 GB margin from #219.
    image_preflight_min_free_gb: float = field(
        default_factory=lambda: float(os.getenv("IMAGE_PREFLIGHT_MIN_FREE_GB", "86"))
    )
    # A job older than this is "an old job" — longer than any healthy 2.1 render (#218: 485 s).
    image_preflight_max_job_age_s: float = field(
        default_factory=lambda: float(os.getenv("IMAGE_PREFLIGHT_MAX_JOB_AGE_S", "600"))
    )
    image_preflight_wait_s: float = field(
        default_factory=lambda: float(os.getenv("IMAGE_PREFLIGHT_WAIT_S", "180"))
    )
    # ── Web search: Serper.dev (Google SERP) API. Replaced Brave (2026-06): Brave
    # killed its free API tier in Feb 2026 (→ metered + a small monthly credit), so the
    # agent's ~80 searches/run blew the quota and 429'd. Serper is cheaper ($0.30–1 /1k)
    # with a 2,500/mo free tier. Key from 1Password AgentCredentials (item "serper.dev",
    # field "API Key") → SERPER_API_KEY in /etc/craicgpt.env on the host. Never commit it.
    serper_api_key: str = field(
        default_factory=lambda: os.getenv("SERPER_API_KEY", "")
    )
    # ── Integrity floors: minimum REAL, link-validated candidates per desk before
    # we'll write an edition. Below these the run HOLDS rather than fabricate/thin.
    # AI default 11 = the structural floor in review.py (headliner 1 + MIN_SUBARTICLES
    # 2 + MIN_SHORTS 8): below it the page literally can't be valid, so we HOLD at
    # research time with a clear reason instead of limping to a gate HOLD. Fun
    # default 4 = review.MIN_FUN.
    min_ai_sources: int = field(
        default_factory=lambda: int(os.getenv("MIN_AI_SOURCES", "11"))
    )
    min_fun_sources: int = field(
        default_factory=lambda: int(os.getenv("MIN_FUN_SOURCES", "4"))
    )
    # How far back the curated AI-source feed harvest looks (hours). 48h covers
    # weekends/quiet days so the AI desk reliably clears its floor from real, dated
    # items (see research/feeds.py + research/ai_sources.py).
    ai_feed_hours: int = field(
        default_factory=lambda: int(os.getenv("AI_FEED_HOURS", "48"))
    )
    # How far back the Irish-creator fun harvest looks (hours). Wider than the AI
    # window (96h ≈ 4 days) because creators upload only a few times a week — too
    # narrow a window leaves fewer than 5 DISTINCT creators with fresh content, and
    # the desk collapses to 2-3 sources. With per-creator diversity selection, a
    # wider pool is what lets every edition field five different creators.
    fun_feed_hours: int = field(
        default_factory=lambda: int(os.getenv("FUN_FEED_HOURS", "96"))
    )
    # The WRITER'S fallback — used ONLY when a write_model call fails or fails validation.
    # NB: this repo names no frontier route (`claude-sonnet-4-6` was a DEAD route → HTTP
    # 400), so the fallback is local and cross-box: the writer is on the M3, this on the DGX.
    #
    # MUST accept `response_format: json_schema`. The writer now binds a schema to every
    # generation call, and `mlx-openai-server` does NOT reject an unsupported one — it
    # ACCEPTS the request and then stalls. Measured 2026-08-24, 4 samples per arm:
    #
    #     m3/mlx/qwen3.6-35b-a3b-unsloth-8bit  + schema  3/4 TIMED OUT at 300 s
    #     m3/mlx/qwen3.6-35b-a3b-unsloth-8bit  no schema 4/4 ok
    #     m3/mlx/qwen3.8-27b-8bit              + schema  4/4 ok
    #
    # So the old 3.6 default would have turned "the DGX wobbled" into three 300-second
    # hangs per item — a worse outage than the one the fallback exists to prevent, and
    # invisible until the day it is needed. Silence is not compatibility: re-run that
    # comparison before pointing this at any new route.
    #
    # Since 2026-12-09 it is the STOCK Qwen4 on the DGX: the writer's net in-app (the proxy
    # falls the DeepSeek writer back to the same route). Stock Qwen4 accepted this writer's
    # schema (it was the writer until 2026-12-09). Since 2026-12-17 it is also the JUDGE,
    # so the judges' fallback no longer follows it (judge_fallback_model).
    fallback_text_model: str = field(
        default_factory=lambda: os.getenv("FALLBACK_TEXT_MODEL", _STOCK_QWEN4_LOW)
    )
    # The RUBRIC JUDGE — grades the finished edition (harmless / on-brand / attributed)
    # via a deepagents RubricMiddleware, replacing the old two-VM (openclaw+hermes)
    # consensus. The grader needs STRUCTURED TOOL-CALLING *and* a model strong enough to
    # drive the RubricMiddleware reviewer-agent loop to a clean stop.
    #
    # 2026-06-07 to 2026-12-09: an INDEPENDENT local judge — qwen3-coder-next (Qwen3-Coder-Next
    # 80B-A3B, 4-bit) on the M3 (:8087), a DIFFERENT family from the writer's Qwen4, so it
    # is a genuine second opinion (not the author marking its own homework). Validated by
    # TERMINATION on a real edition (~2 calls / ~7s; discriminates a broken edition → HOLD).
    # The earlier 12B gemma path is DEAD — a 12B can't terminate the deepagents reviewer loop
    # (one grade_edition invoke made 490+ LLM calls with no verdict). Don't cap max_tokens;
    # validate ANY new judge by termination on a REAL edition.
    #
    # 2026-12-09 to 2026-12-17: Qwen3.8-27B dense on the M3 (:8086). On the live 2026-12-09
    # edition its fallback, the stock Qwen4 `-low`, approved the edition (`satisfied`, 14 s)
    # and passed all 18 articles (22 s).
    #
    # UPDATE 2026-12-17 (Graham): validation moves to the stock Qwen4 on the DGX,
    # dgx/vllm/qwen4-35b-a3b-nvfp4-low, a different family and a different box from the
    # DeepSeek writer. It takes the Qwen4 card's sampling by route name (thinking: 1.0 /
    # 0.95), so a call site's temperature 0 does not reach it and a regrade can flip.
    # The judge is NEVER an abliterated build: both judges refuse one
    # (providers/litellm.refuse_abliterated_judge) and their fallback grades instead.
    #
    # TO CHANGE IT (no code edit needed): set the JUDGE_MODEL env var (on the host, in
    #   /etc/craicgpt.env) to another route that (a) emits real tool_calls and (b)
    #   TERMINATES the grader loop in a handful of calls (not hundreds) — see
    #   rubric_review.py "Switching the judge".
    judge_model: str = field(
        default_factory=lambda: os.getenv("JUDGE_MODEL", _STOCK_QWEN4_LOW)
    )
    # Both judges' fallback (grade_edition, grade_articles), ONE try when the judge fails:
    # the same stock Qwen4 on the M3's llama.cpp, cross-box (2026-12-17). Its own setting,
    # JUDGE_FALLBACK_MODEL; it no longer follows FALLBACK_TEXT_MODEL, which is the judge
    # itself now. Never an abliterated build. The verdict's `judge_model` names the fallback
    # whenever it was asked; a proxy failover of the judge still names the judge. Both judges
    # failing HOLDs the edition (never auto-published ungraded).
    judge_fallback_model: str = field(
        default_factory=lambda: os.getenv("JUDGE_FALLBACK_MODEL", _STOCK_QWEN4_M3_LOW)
    )

    # ── Generation parameters ─────────────────────────────────────────────────
    # The temperature for a call that names none. It does NOT reach a Qwen4 or DeepSeek
    # route: providers/litellm.sampling_for sends those their model card's set by route
    # name (Qwen4 thinking 1.0 / top_p 0.95; DeepSeek 1.0 / 1.0), and every default text
    # route is one of the two, so today it reaches no default route.
    temperature: float = field(
        default_factory=lambda: float(os.getenv("CONTENT_TEMPERATURE", "0.8"))
    )
    # Per-call output cap. Kept well below the model's context window so a long
    # agentic run (accumulated tool outputs) doesn't blow the input+output total.
    max_tokens: int = field(
        default_factory=lambda: int(os.getenv("CONTENT_MAX_TOKENS", "4096"))
    )
    # Summarise the running history once it crosses this many input tokens, to
    # keep long research loops under the model's context window (both Qwen4 primaries
    # are served at 262144; 60k was set under the previous 131k route and still leaves
    # comfortable headroom for the next prompt + output).
    summarize_at_tokens: int = field(
        default_factory=lambda: int(os.getenv("CONTENT_SUMMARIZE_AT_TOKENS", "60000"))
    )
    request_timeout: float = field(
        default_factory=lambda: float(os.getenv("CONTENT_REQUEST_TIMEOUT", "180"))
    )
    # IMAGE requests need their own, far longer ceiling — an image is not a chat call.
    # A 28-step FLUX.2 [dev] render at 1024x1024 takes ~720 s, and the openai SDK's
    # DEFAULT read timeout is 600 s. On 2026-08-26 that mismatch cost a whole edition:
    # every hero image hung up at 600 s mid-render, fell back to qwen-image, and left
    # ComfyUI still finishing the abandoned flux job (it does not cancel) — so the
    # fallback queued behind it AND forced a 93 GB model-set swap in both directions.
    # Two images in 129 minutes; the run was terminated.
    #
    # 1800 s is what every OTHER hop already allows, so the client was the only ceiling:
    #   LiteLLM image routes   timeout: 1800, num_retries: 0
    #   nginx                  proxy_read_timeout / proxy_send_timeout 1800s
    #   ComfyUI shim           QUEUE_WAIT_SEC 1500
    # Keep this >= the slowest tier's RenderSpec.est_seconds — there is a test for it.
    # Since #154 it is the CEILING, not the working limit: every request also carries its
    # own per-image deadline (image_deadline_factor/floor below), far shorter.
    image_request_timeout: float = field(
        default_factory=lambda: float(os.getenv("IMAGE_REQUEST_TIMEOUT", "1800"))
    )

    # ── Daily composition (resolved during grilling: 13 AI + 5 fun) ───────────
    num_ai_shorts: int = field(
        default_factory=lambda: int(os.getenv("NUM_AI_SHORTS", "10"))
    )
    num_ai_subarticles: int = field(
        default_factory=lambda: int(os.getenv("NUM_AI_SUBARTICLES", "2"))
    )
    num_fun_stories: int = field(
        default_factory=lambda: int(os.getenv("NUM_FUN_STORIES", "5"))
    )

    # ── Publishing ────────────────────────────────────────────────────────────
    # Draft editions land under this prefix (noindex) pending human approval;
    # approved editions are promoted to the live ``content/`` prefix.
    preview_prefix: str = field(
        default_factory=lambda: os.getenv("S3_PREVIEW_PREFIX", "preview")
    )
    content_prefix: str = field(
        default_factory=lambda: os.getenv("S3_CONTENT_PREFIX", "content")
    )
    s3_bucket: str = field(
        default_factory=lambda: os.getenv("S3_BUCKET", "craicgpt-ie-production")
    )
    aws_region: str = field(
        default_factory=lambda: os.getenv("AWS_REGION", "eu-west-1")
    )
    cloudfront_distribution_id: str = field(
        default_factory=lambda: os.getenv("CLOUDFRONT_DISTRIBUTION_ID", "")
    )
    site_base_url: str = field(
        default_factory=lambda: os.getenv("SITE_BASE_URL", "https://craicgpt.ie")
    )
    # HITL passive-approval window. A JUDGEMENT-held edition (rubric HOLD, but
    # structurally valid) is escalated to Graham on Telegram; if no human directive
    # lands within this many minutes, the gate PASSIVELY approves it (publishes). 0
    # disables the timeout (classic hold-until-human). A structurally-broken edition or
    # one with dead links is NEVER passively published — that always hard-holds.
    hitl_passive_minutes: int = field(
        default_factory=lambda: int(os.getenv("CRAICGPT_HITL_PASSIVE_MINUTES", "60"))
    )
    # Local scratch dir where the image tool writes generated PNGs before publish
    # uploads them. Keeps base64 out of the agent's context window.
    image_dir: str = field(
        default_factory=lambda: os.getenv("CRAICGPT_IMAGE_DIR", "/tmp/craicgpt-images")
    )

    # Durable per-run log dir. The Conductor worker on .75 doesn't persist the cli
    # subprocess stdout, so a transient feed failure (the [feeds] WARNINGs) was
    # invisible (2026-06-16). The cli tees all logging to <log_dir>/run-<date>.log.
    # Relative paths resolve to the repo root (→ /opt/craicgpt.ie/logs on .75).
    log_dir: str = field(default_factory=lambda: os.getenv("CRAICGPT_LOG_DIR", "logs"))

    # ── Internationalisation (multi-lingual editions) ─────────────────────────
    # TUTORIAL: write-once, translate-many.
    # ONE English edition is researched, written and judged; it is then TRANSLATED
    # into every other language (generate/translate.py) — one extra LLM pass per
    # language over the finished prose, NOT a fresh native generation. The FIRST
    # entry is the SOURCE language (always English): it is generated natively, the
    # rest are translations of it. Content is stored per-language under
    # ``/<lang>/content/…`` and only these languages carry audio (they are the
    # Qwen3-TTS-supported set). Env-driven so the fleet can widen/narrow the daily
    # set with no code change — e.g. CRAICGPT_LANGUAGES="en,de,fr".
    languages: list[str] = field(
        default_factory=lambda: [
            s.strip()
            for s in os.getenv("CRAICGPT_LANGUAGES", "en,de,es,it,ja,fr").split(",")
            if s.strip()
        ]
    )
    source_language: str = field(
        default_factory=lambda: os.getenv("CRAICGPT_SOURCE_LANGUAGE", "en")
    )
    # How many languages TRANSLATE AT ONCE (cmd_run, and a remove-and-publish
    # re-translation; how: cli._translate_languages). The DGX translator runs 16 vLLM
    # sequences and took ~8 min a language one at a time. Default 3, clamped to 1..6
    # (the default set translates five); 1 = one language at a time. A value that is not
    # a whole number logs a warning and means the default.
    translate_concurrency: int = field(
        default_factory=lambda: _clamped_int("CRAICGPT_TRANSLATE_CONCURRENCY", 3, 1, 6)
    )

    # ── Narration / audio (per-article readings + the daily dad↔son podcast) ──
    # TTS runs on the M3 mlx-audio server (Qwen3-TTS-12Hz Base, Full-ICL voice clone).
    # NB: this is a CUSTOM contract (ref_audio + ref_text), NOT the OpenAI /audio/speech
    # shape — so we POST directly to the M3 rather than naming a route through the LiteLLM
    # proxy. The reference WAVs live on the M3 (read by path); the matching transcripts
    # ship in generate/voice_refs/. Production narration runs on .75 (calls the M3 over
    # the LAN) or on the M3 itself — never the laptop.
    audio_tts_base_url: str = field(
        default_factory=lambda: os.getenv("AUDIO_TTS_BASE_URL", "http://192.168.50.206:8081/v1")
    )
    audio_tts_model: str = field(
        default_factory=lambda: os.getenv(
            "AUDIO_TTS_MODEL", "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"
        )
    )
    # M3-side reference WAVs (the server reads them by path). Graham = narrator + dad;
    # Tom = his 14-yo son, the podcast co-host. Both approved 2026-06-06.
    graham_ref_audio: str = field(
        default_factory=lambda: os.getenv(
            "GRAHAM_REF_AUDIO", "/Users/graz/ai-models/voice-ref/graham/ref.wav"
        )
    )
    tom_ref_audio: str = field(
        default_factory=lambda: os.getenv(
            "TOM_REF_AUDIO", "/Users/graz/ai-models/voice-ref/tom/ref.wav"
        )
    )
    # Base dir on the M3 for parody-persona voice-clone refs: <base>/<voice_key>/ref.wav
    # (graham/tom live under here too); transcripts ship in generate/voice_refs/<key>.txt.
    voice_ref_base: str = field(
        default_factory=lambda: os.getenv("VOICE_REF_BASE", "/Users/graz/ai-models/voice-ref")
    )
    # Parody voices whose ref WAV is actually DEPLOYED on the M3 (comma-separated keys).
    # Only these render in their cloned voice; the rest fall back to the text "character"
    # framing. Grows as the impressionist's refs land — set on .75 (no code change).
    available_parody_voices: str = field(
        default_factory=lambda: os.getenv("CRAICGPT_PARODY_VOICES", "")
    )
    # Local scratch dir for generated audio before publish uploads it to S3.
    audio_dir: str = field(
        default_factory=lambda: os.getenv("CRAICGPT_AUDIO_DIR", "/tmp/craicgpt-audio")
    )
    # ── Narration budgets (the engine is fail-soft PER CHUNK but unbounded in
    # AGGREGATE — a slow M3 once ran narrate 4.5h and the Conductor task timed out
    # the whole edition, 2026-06-20). These bound the wall-clock so narration
    # degrades to partial audio instead of a timeout. Narration is enrichment —
    # the text is already published — so partial audio never costs quality. ──────
    # Per-chunk retry ceiling: a transient M3 blip on one chunk retries instead of
    # nulling the whole article's audio; bounded so it can't run away.
    narrate_chunk_retries: int = field(
        default_factory=lambda: int(os.getenv("NARRATE_CHUNK_RETRIES", "1"))
    )
    # Per-LANGUAGE budget: past it, the remaining articles in that language read
    # without audio (audio_url=None) and the podcast render is skipped. ~20 min.
    narrate_language_budget_s: int = field(
        default_factory=lambda: int(os.getenv("NARRATE_LANGUAGE_BUDGET_S", "1200"))
    )
    # OVERALL budget across all languages (enforced by the Conductor worker around
    # the per-language loop). ~2.5h — well under the narrate task's 16200s backstop.
    narrate_overall_budget_s: int = field(
        default_factory=lambda: int(os.getenv("NARRATE_OVERALL_BUDGET_S", "9000"))
    )
    # Per-chunk TTS CONCURRENCY: how many chunk syntheses to fire at the M3 at once.
    # TUTORIAL: the M3 has ONE Metal GPU; a single TTS stream already runs near
    # real-time (RTF ~0.9), so it leaves only MODEST spare compute. A 2026-06-24
    # benchmark measured 2-wide ≈ 1.36x, 4-wide ≈ 1.20x, 8-wide ≈ 0.83x (oversubscribed
    # → slower than serial). So 2 is the sweet spot — and it ONLY pays off when the M3
    # mlx-audio server runs with >1 worker process (a single-worker server serialises
    # and goes NEGATIVE: 0.4–0.7x). Default 1 = today's exact sequential behaviour; set
    # NARRATE_TTS_CONCURRENCY=2 once the server has --workers 2. Chunk-level only — the
    # per-article/per-language loops stay sequential so the budget accounting (above) and
    # the stitch order are untouched.
    narrate_tts_concurrency: int = field(
        default_factory=lambda: max(1, int(os.getenv("NARRATE_TTS_CONCURRENCY", "1")))
    )
    # Mastering backend for the final audio polish (level-match voices, de-box EQ,
    # loudness, limiter). "ffmpeg" = the portable two-pass chain (runs on .75 today);
    # "none" disables mastering (raw stitch). Reserved: "apple" = an M3-side Match-EQ
    # pass once wired. The chain is best-effort — any failure falls back to the input.
    audio_master: str = field(
        default_factory=lambda: os.getenv("CRAICGPT_AUDIO_MASTER", "ffmpeg")
    )
    # Master switch for the narration step (per-article audio + the podcast).
    enable_narration: bool = field(
        default_factory=lambda: os.getenv("ENABLE_NARRATION", "true").lower() == "true"
    )

    # ── Operator notifications (ops events + Telegram) ────────────────────────
    # Since fleet #206 item 5 the .75 engine does NOT message Graham directly for
    # the edition lifecycle: it posts a grazlab.ops.event/1 to the fleet's
    # `ops_event` Conductor workflow (map #185 decision 4 — one ops bot, pages only
    # for not_published / service_down / decision_needed, the rest in the 08:00
    # digest). The fleet worker on .75 does the paging. Telegram from HERE is a
    # fallback for a `held` page when that lane fails, on ONE bot: the ops bot
    # (@GrazLabWatch_bot) when its token is set, else the first configured agent
    # bot. Never both — both agent bots DM the same chat, so "both" was "twice".
    conductor_url: str = field(
        default_factory=lambda: os.getenv("CONDUCTOR_URL", "http://192.168.50.75:8080/api")
    )
    # How long notify_held waits for the ops_event workflow to report whether it
    # paged, before falling back to its own single-bot Telegram (0 → never wait,
    # always fall back — the pre-digest behaviour).
    ops_page_wait_seconds: float = field(
        default_factory=lambda: float(os.getenv("CRAICGPT_OPS_PAGE_WAIT", "20"))
    )
    # The ops bot's token — the same env NAME the fleet/sentinel use for it.
    telegram_watch_bot_token: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_SENTINEL_BOT_TOKEN", "")
    )
    telegram_openclaw_bot_token: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_OPENCLAW_BOT_TOKEN", "")
    )
    telegram_hermes_bot_token: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_HERMES_BOT_TOKEN", "")
    )
    # Operator's Telegram chat id (every bot's allowlisted recipient).
    telegram_chat_id: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", "")
    )
    telegram_openclaw_chat_id: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_OPENCLAW_CHAT_ID", "")
    )
    telegram_hermes_chat_id: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_HERMES_CHAT_ID", "")
    )


# Module-level singleton, mirroring the ``cfg`` pattern in config.py.
content_cfg = ContentConfig()
