# 04 — One LiteLLM Proxy, Many Models

## The core insight

In v2 the code juggled three SDKs (`ChatAnthropic`, `ChatGoogleGenerativeAI`, a localhost
`ChatOpenAI`). v3 keeps the same LangChain `ChatModel` abstraction but points it at **one
integration point**: the grazlab **LiteLLM proxy**. LiteLLM speaks the OpenAI wire format
for **both chat and image generation**, and routes by **model name** across the whole
fleet. So we never hard-code an engine URL — we name a route and let LiteLLM place it on
the right box.

```python
# content_pipeline/providers/litellm.py
from langchain_openai import ChatOpenAI

def get_litellm_llm(model, *, temperature=None, max_tokens=None, extra_body=None):
    return ChatOpenAI(
        model=model,                              # e.g. "dgx/vllm/qwen4-35b-a3b-nvfp4-low"
        base_url=content_cfg.litellm_base_url,    # the ONE proxy
        api_key=content_cfg.litellm_api_key,      # "sk-no-key-required" — LiteLLM accepts a dummy
        # Qwen4 route → the model card's sampling, whatever was asked for;
        # any other model → the temperature the call site asked for.
        **sampling_for(model, thinking=thinks(model, extra_body),
                       temperature=content_cfg.temperature if temperature is None else temperature),
        max_tokens=content_cfg.max_tokens if max_tokens is None else max_tokens,
        timeout=request_timeout_for(model),
        max_retries=2,
        **({"extra_body": extra_body} if extra_body else {}),
    )
```

Construction does **no** network I/O — the endpoint is only hit on `.invoke()`. Want a
different model? Change the string. That's the whole multi-provider story.

---

## The grazlab fleet behind the proxy

| Box | Role | Example routes |
|-----|------|----------------|
| **DGX Spark** | The **independent rubric judge**, the **translator** (since 2026-12-18) and the writer's cross-box fallback (stock Qwen4) | `dgx/vllm/qwen4-35b-a3b-nvfp4-low` (+ `-long` for translations) (Qwen4-35B-A3B; `-high` pins the higher thinking level, `-long` the 1800 s envelope) |
| **M3 Ultra (Mac Studio)** | Research brain + prose (the abliterated DeepSeek V4.1 Flash) + images + the judges' fallback + **TTS voice clones** | `m3/mlxserve/deepseek-v4.1-flash-1214-unc`, `m3/comfy/qwen-image-2.1` (+ `-turbo`), `m3/llamacpp/qwen4-35b-a3b-q8kxl-low` (+ `-long`, the translator's fallback), `Qwen3-TTS` (mlx-audio) |
| **Fallback** | Local (the proxy has **no** frontier route): the writer crosses to the stock Qwen4 on the DGX, the judge to the stock Qwen4 on the M3 | `dgx/vllm/qwen4-35b-a3b-nvfp4-low` (writer), `m3/llamacpp/qwen4-35b-a3b-q8kxl-low` (judges) |

Route names come from the fleet catalog (`grazlab-llm-fleet` repo, `catalog/models.yaml`).
Promoting a new model there makes it reachable here by name — no code change. The proxy
itself is public HTTPS (`https://llm.grazlab.thescriptingpaddy.com/v1` by default), so the
same `.env` works from a laptop or the Conductor host.

---

## The three roles the engine binds

The config picks a route per *role* (override any with an env var):

```python
# content_pipeline/content_config.py
brain_model         = os.getenv("BRAIN_MODEL",        "m3/mlxserve/deepseek-v4.1-flash-1214-unc")  # research agent loop (abliterated DeepSeek)
write_model         = os.getenv("WRITE_MODEL",        "m3/mlxserve/deepseek-v4.1-flash-1214-unc")  # article prose (abliterated DeepSeek)
translate_model     = os.getenv("TRANSLATE_MODEL",    "dgx/vllm/qwen4-35b-a3b-nvfp4-low-long")  # translations, 1800 s (since 2026-12-18)
translate_fallback_model = os.getenv("TRANSLATE_FALLBACK_MODEL", "m3/llamacpp/qwen4-35b-a3b-q8kxl-low-long")  # its cross-box net
image_model         = os.getenv("IMAGE_MODEL",        "m3/comfy/qwen-image-2.1")               # illustrations (leads + fun)
image_thumbnail_model = os.getenv("IMAGE_THUMBNAIL_MODEL", "m3/comfy/qwen-image-2.1-turbo")  # the 10 shorts
fallback_text_model = os.getenv("FALLBACK_TEXT_MODEL", "dgx/vllm/qwen4-35b-a3b-nvfp4-low")   # the writer's cross-box fallback
```

- **brain** needs solid tool-calling (it drives the agentic search/curation loop). Since
  2026-12-17 it is the abliterated DeepSeek V4.1 Flash 1214 on the M3, the same route as the
  writer (Graham: generation on the abliterated model, validation on Qwen4; the abliterated
  Qwen4 held it from 2026-12-09). Its name pins no level, so `thinking_policy` asks it for
  `low`, the level the pipeline's time budgets were set at. The agent loop has no in-app
  fallback; the proxy falls the route back to the stock DGX Qwen4 `-low`. Asked for `low` it
  returned structured `web_search` calls on a two-tool prompt (2026-12-17). The way back is
  one line:
  `BRAIN_MODEL=dgx/vllm/qwen4-35b-a3b-nvfp4-low`, or `-high` for the higher level (Qwen4's model
  card says lower effort fails more often in multi-turn agentic work; `-high` is several times
  slower per turn, and the research budget has not been re-measured at it).
- **write** produces the prose: since 2026-12-17 the abliterated DeepSeek V4.1 Flash 1214
  (refusals removed) on the M3, behind mlx-serve. Translations ran on its `-long` twin until
  2026-12-18, when they moved back to the stock DGX Qwen4 `-low-long` (`TRANSLATE_MODEL`, the
  proxy's 1800 s envelope; 19-40 min a language on DeepSeek, and its multilingual quality was
  never measured), falling back to the M3's stock Qwen4 `-low-long`
  (`TRANSLATE_FALLBACK_MODEL`). The writer's cross-box fallback is stock Qwen4 on
  the DGX (the writer until 2026-12-09, and since 2026-12-17 also the judge),
  which handles the small structured calls well — and, crucially, accepts `response_format: json_schema`
  (the older 3.6 route *stalls* on a schema rather than erroring, which is worse than failing).
- **image** is Qwen-Image 2.1 (7B DiT + Qwen3-VL-8B encoder, BF16, via ComfyUI on the M3) at
  40 steps for the leads and the fun desk, and its 8-step sibling **2.1-Turbo** for the ten
  AI shorts. Each is the other's **per-image** fallback: a render that fails or overruns its
  own deadline is re-drawn on the other model, and `_image_model` records which one drew it.
  They share one encoder + VAE (~46 GB), so crossing over costs no reload. Chosen 2026-11-02
  by a bake-off on three bars — no stalls, exact supplied captions, all four cartoon styles
  (grazlab-llm-fleet #221). *History:* FLUX.2 [dev] held the route from August; its 93 GB
  set twice hung while loading under memory pressure. Steps are per model —
  see `RouteProfile` in `generate/image_styles.py`.

---

## Per-model quirks you set via `extra_body`

LiteLLM forwards extra request fields to the engine. The most important one here is
"thinking": a Qwen route can emit a reasoning preamble that eats the whole token budget
before any JSON appears. The engine decides per ROUTE, in one function:

```python
from content_pipeline.providers.litellm import get_litellm_llm, thinking_policy

model = "dgx/vllm/qwen4-35b-a3b-nvfp4-low"
extra_body, max_tokens = thinking_policy(model, 8000)
# a thinking route (LLM_THINKING_MODELS): reasoning at the level its NAME pins (`-low`,
#   `-high`), max_tokens widened by 2048 for the reasoning, and a >= 360 s client timeout
# every other route: {"chat_template_kwargs": {"enable_thinking": False}}, max_tokens as given
get_litellm_llm(model, max_tokens=max_tokens, extra_body=extra_body)
```

On the fleet's pinned names (`…-low`, `…-high`) the route name IS the thinking level: the
proxy drops a caller's `chat_template_kwargs` there, so `thinking_policy` never sends a
`reasoning_effort` that disagrees with the name.

Sampling is the second per-model quirk, and it lives in the same file. Qwen4's model card
gives two sampling sets and no temperature-0 mode, so `get_litellm_llm` sends a Qwen4 route
the card's set whatever the call site asked for (`sampling_for`: temperature 1.0 / top_p 0.95
when thinking; 0.7 / 0.8 / presence_penalty 1.5 when not). Every other model keeps the
temperature its call site passed, except DeepSeek, which takes its own card's one set
(temperature 1.0, top_p 1.0) and a `max_tokens` of at least 32,768. The writer is DeepSeek and
its fallback and both judges are Qwen4, so the configured 0.8 reaches no default route today.

This is the v3 analogue of v2's `convert_system_message_to_human=True` Gemini quirk — a
single place to encode "what this particular model needs", without leaking it into the
chain code.

---

## Local-first, cross-box fallback (the open-source-first contract)

We *want* the local models to do the work — that's the point of the project, and it's what
the published "_text_model" note should usually say. But a flaky local run shouldn't ship a
dud. `run_with_fallback` tries local, validates the output, and only on failure retries on
the fallback route — recording which model actually ran (honest attribution) and why local
failed (so the eval loop can turn it into a regression case).

> **There is no frontier in this system.** The grazlab proxy serves local routes only, so
> "fallback" means *the other box* — the writer's work on the M3 retried on the DGX. `claude-sonnet-4-6`
> was carried in these docs as a fallback for a while and was always a DEAD route (HTTP 400).
> The contract is open-source top to bottom, not open-source-with-a-safety-net.

```python
result = run_with_fallback(
    fn=lambda model: write_with(model, inputs),
    local_model=content_cfg.write_model,
    fallback_model=content_cfg.fallback_text_model,
    validate=lambda out: bool(out and out.get("headliner")),
)
# result.model_used → stamped as the piece's _text_model; result.fell_back / result.error logged
```

If both attempts fail it raises — never a silent dud. See
[02-lcel-and-chains.md](02-lcel-and-chains.md) for the full pattern.

---

## Environment Variables Summary

```bash
# .env (local) or /etc/craicgpt.env (host) — never commit

LITELLM_BASE_URL=https://llm.grazlab.thescriptingpaddy.com/v1
LITELLM_API_KEY=sk-no-key-required

BRAIN_MODEL=m3/mlxserve/deepseek-v4.1-flash-1214-unc   # agent loop; the abliterated DeepSeek, same as the writer
WRITE_MODEL=m3/mlxserve/deepseek-v4.1-flash-1214-unc   # the abliterated DeepSeek
TRANSLATE_MODEL=dgx/vllm/qwen4-35b-a3b-nvfp4-low-long   # translations (since 2026-12-18)
TRANSLATE_FALLBACK_MODEL=m3/llamacpp/qwen4-35b-a3b-q8kxl-low-long   # their cross-box net
IMAGE_MODEL=m3/comfy/qwen-image-2.1
IMAGE_FALLBACK_MODEL=m3/comfy/qwen-image-2.1-turbo
IMAGE_THUMBNAIL_MODEL=m3/comfy/qwen-image-2.1-turbo
IMAGE_THUMBNAIL_FALLBACK_MODEL=m3/comfy/qwen-image-2.1
FALLBACK_TEXT_MODEL=dgx/vllm/qwen4-35b-a3b-nvfp4-low   # the writer's cross-box fallback
JUDGE_MODEL=dgx/vllm/qwen4-35b-a3b-nvfp4-low            # both judges: stock Qwen4, DGX
JUDGE_FALLBACK_MODEL=m3/llamacpp/qwen4-35b-a3b-q8kxl-low  # both judges' one fallback: stock Qwen4, M3

SERPER_API_KEY=...                  # web_search via Serper.dev (doc 05)

S3_BUCKET=craicgpt-ie-production
CLOUDFRONT_DISTRIBUTION_ID=E1...
AWS_ACCESS_KEY_ID=AKIA...
AWS_SECRET_ACCESS_KEY=...
```

---

## Running your own proxy

No grazlab? Stand up LiteLLM in front of whatever you have (Ollama, vLLM, an MLX server, a
a hosted-provider key) and point `LITELLM_BASE_URL` at it. Name your routes in LiteLLM's config,
then set `BRAIN_MODEL`/`WRITE_MODEL`/`IMAGE_MODEL`/`FALLBACK_TEXT_MODEL`/`JUDGE_MODEL`/`JUDGE_FALLBACK_MODEL` to those names.
The engine code doesn't change — that's the point of routing by name through one proxy.

---

## Where to Find This in the Craic Gazette

| Concept | File |
|---------|------|
| Model factory | `content_pipeline/providers/litellm.py` (`get_litellm_llm`) |
| Local-first fallback | `content_pipeline/providers/litellm.py` (`run_with_fallback`) |
| Route + parameter config | `content_pipeline/content_config.py` |
| Fleet catalog (source of route names) | `grazlab-llm-fleet` repo → `catalog/models.yaml` |

---

## Key Takeaway

> One `base_url`, many models. `get_litellm_llm("<route>")` reaches any box on the fleet by
> name; `run_with_fallback` keeps the work open-source-first and crosses to the other box
> only when it has to — honestly recording which one ran.
