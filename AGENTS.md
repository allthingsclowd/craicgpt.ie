# AGENTS.md

Single source of truth for AI agents working in this repository, per the AGENTS.md
spec. `CLAUDE.md` is a symlink to this file.

---

## Project Overview

**The Craic Gazette** is an AI-powered Irish daily newspaper — fun, witty, and
refreshingly free of doom. Each morning it generates a fresh edition with two desks:

1. An **AI-landscape desk** — what changed in the AI world in the last 24 hours
   (1 headliner + 2 subarticles + 10 shorts), in Graham's house voice.
2. A **Craic & Throttle desk** — a creator digest that credits real creators:
   Irish AND British comedians (deliberate bias for female comedians — Sarah
   Millican, Katherine Ryan, Rosie Jones…) plus ALL things Honda motorcycles
   (official Honda moto channels + UK bike press filtered to Honda), rewritten as
   up to 5 short pieces. Freshness-first (24h → 48h → 96h ladder, ranked by view
   count); a thin desk publishes short — it NEVER holds the paper.

It is built **open-source-first**: the work is done by local models on the grazlab
homelab fleet (reached through one **LiteLLM proxy**). There is **no frontier model** in
the system — a failed call crosses to the other box, not to a hosted API. It doubles as a **LangChain deep-agent tutorial** — every file is
heavily commented, and the website's "Under the Hood" drawer replays the agent's
actual run from a trace embedded in each edition.

> **Update 2026-12-18: translations moved back to the DGX Qwen4** (Graham: "move the
> translations onto the dgx, I did not investigate if Deepseek had the multi language
> capability"). The translator is `dgx/vllm/qwen4-35b-a3b-nvfp4-low-long` (`TRANSLATE_MODEL`), with
> one in-app fallback to the M3's `m3/llamacpp/qwen4-35b-a3b-q8kxl-low-long`
> (`TRANSLATE_FALLBACK_MODEL`, the other box; never DeepSeek, never abliterated). On the DeepSeek
> `-long` twin each language took 19-40 min, one at a time; the 2026-12-18 run hit the 3 h generate
> cap with only de and es done, and Conductor's retry started a second edition. The translator is
> the judge's model, but the judge reads only English, so it never grades its own translation.

> **Update 2026-12-17 — the DeepSeek writer and the Qwen4 judge (Graham's decision).**
> Content GENERATION (the research brain, articles, fun stories, banter, image gags, brief,
> About; translations until 2026-12-18) runs on the **abliterated DeepSeek V4.1 Flash 1214** on the M3's
> mlx-serve, `m3/mlxserve/deepseek-v4.1-flash-1214-unc`,
> keyless for now. VALIDATION (both judges) runs on the stock **Qwen4-35B-A3B on the DGX**,
> `dgx/vllm/qwen4-35b-a3b-nvfp4-low`, falling back in-app to the M3's stock Qwen4
> `m3/llamacpp/qwen4-35b-a3b-q8kxl-low`. The judge is never an abliterated build (both judges
> refuse one). Qwen3.8 is gone from the live code: Qwen3.8-27B no longer judges, and Flash-Next's
> retired name is no longer shimmed. The abliterated Qwen4 (`m3/mlxserve/qwen4-35b-a3b-unc-8bit`),
> the writer from 2026-12-09, was switched off on 2026-12-17. See "Using DeepSeek and Qwen4"
> below and "Text routes in prod (2026-12-17)" under Deployment.

> **History:** this was once a 3-way *model comparator* (Claude/Gemini/local on the
> same prompt). That v2 is **dead.** The live system is the v3 deep-agent daily
> paper described here. Ignore `content_pipeline/{agents,chains,prompts,publisher,tools}/`
> and `providers/{claude,gemini,lmstudio}.py` — they are v2 leftovers, not the pipeline.

---

## Common Development Commands

```bash
# Install
pip install -r content_pipeline/requirements.txt

# Tests (real pytest — ~190+ tests, mostly offline with injected fetch/LLM stubs)
python -m pytest -q

# Generate an edition locally (writes a DRAFT to S3 preview/ + images + verdict-rubric)
python -m content_pipeline.agent.cli run --publish-draft --date 2026-06-05

# Force a fresh same-day version when the news pool is thin (skip recency de-dup)
python -m content_pipeline.agent.cli run --no-recency --publish-draft --date 2026-06-05

# Host-side validate a draft the way the publish gate does (structural + live link-check)
python -m content_pipeline.agent.cli validate --date 2026-06-05 --check-links

# The publish gate: publish live on the rubric APPROVE verdict + host validation + link-check
python -m content_pipeline.agent.cli gate --publish --date 2026-06-05

# Narrate a validated edition: per-article audio + the dad↔son podcast (banter ungated),
# uploaded to S3 (preview/ unless --live). Runs on .75 or the M3 (calls the M3 TTS), NOT the laptop.
python -m content_pipeline.agent.cli narrate --date 2026-06-05 --prefix content --publish

# Other CLI verbs: verdict / consensus / announce / override / remediate / directive / syndicate / message
python -m content_pipeline.agent.cli --help
```

> **Tooling note.** There is no `Makefile`/`pyproject.toml` here; `make lint`/`make test`
> from the global AGENTS.md do **not** exist in this repo. Use `python -m pytest`.
> The root `test_*.py` files are stale **Lambda-era** scripts (not pytest) — ignore them.

---

## Architecture

The edition is built in two phases on purpose. The **deep agent does research only**
(reliably writing candidate JSON to its virtual filesystem); the **harness writes the
articles deterministically** from those candidates — because the agent's single giant
`write_file` kept getting mangled by the local vLLM tool-call parser. Mechanical work
(curation, persona assignment, images, snapping URLs) is done in code, not by the LLM.

```
Conductor (Orkes OSS) on .75 — cron craicgpt_daily_0500 @05:00 UTC
   │  worker shells out:  python -m content_pipeline.agent.cli run --publish-draft
   ▼
run_edition (content_pipeline/agent/editor_in_chief.py)
   │
   ├─ 1. RESEARCH — Editor-in-Chief deep agent (deepagents.create_deep_agent)
   │      plans (write_todos) → delegates via `task` to subagents:
   │        • fun-news-researcher      → research/fun_candidates.json
   │        • ai-landscape-researcher  → research/ai_candidates.json
   │        • link-validator
   │      tools: web_search (Serper API), fetch_page, validate_link
   │
   ├─ 2. HARVEST + CURATE (deterministic) — merge curated RSS/Atom feeds
   │      (research/ai_sources.py, research/fun_sources.py — harvests RETRIED ×3),
   │      then drop grim/political, recently-published, duplicate and
   │      UNREACHABLE-source stories. HOLD the whole edition (EditionHeld) only if
   │      the AI desk is below its integrity floor — the fun desk is a TARGET, not
   │      a floor (thin/empty publishes with what we have, traced honestly).
   │
   ├─ 3. WRITE (deterministic) — generate/writer.py turns candidates into prose
   │      (AI section in one JSON call; each fun story in Graham's voice, crediting
   │      the creator). LiteLLM brain + writer = the ABLITERATED DeepSeek V4.1 Flash 1214 on the M3 (mlx-serve, Graham 2026-12-17), stock DGX Qwen4 the writer's cross-box fallback.
   │      MOTO items carry a hard "this is a BIKE, never a car" constraint + a
   │      car-noun check with ONE re-write (writer.car_words_in).
   │      _snap_ai_sources forces every written source_url onto a validated candidate.
   │
   ├─ 4. IMAGES (deterministic) — generate/images.py (LiteLLM image routes, Qwen-Image 2.1
   │      + 2.1-Turbo, ComfyUI on the M3; FLUX.2 [dev] left the path 2026-11-02, #154).
   │      A read-only MEMORY PRE-FLIGHT (generate/image_preflight.py) reads the shim's
   │      /health first: sick → wait ≤180s → page decision_needed ONCE → proceed anyway.
   │      a cartoon for EVERY article (18: headliner + 2 subs + 10 shorts + 5 fun).
   │      Each depicts a one-line VISUAL GAG invented per story (generate/image_gag.py)
   │      rather than a literal headline. ONE house cartoon style per edition, rotating
   │      DAILY across four looks (Beano / Simpsons / Saturday-morning / plasticine) —
   │      a true day-ordinal cycle, so consecutive editions never repeat. ROUTES are
   │      PER TIER: leads + fun on Qwen-Image 2.1 (1024²@40, ~175s) with Turbo as
   │      fallback; the 10 shorts on 2.1-TURBO (768², fixed 8 steps, ~30s) with 2.1 as
   │      fallback (Graham, 2026-11-02) ≈ 28 min of images. The fallback is PER IMAGE,
   │      each attempt under its own DEADLINE (2.5× est, floor 240s — minutes, not the
   │      1800s ceiling); `_image_model` names the route that drew it.
   │      EVERY tier carries a caption, supplied verbatim from the gag step (never
   │      requested); budgets 12/8/5 words. Translations share these images, so a
   │      caption stays English on every language.
   │
   ├─ 5. COMPILE (compile.py, schema v3)
   │
   ├─ 6. JUDGE (in-pipeline, rubric_review.grade_edition) — a deepagents
   │      RubricMiddleware grades the FINISHED edition (harmless/on-brand/attributed)
   │      on an INDEPENDENT local model (stock Qwen4 -low on the DGX — distinct from the writer, never abliterated; the M3's stock Qwen4 -low its one fallback).
   │      Verdict → paper["edition"]["rubric"]; cli publishes the EN draft + images +
   │      verdict-rubric.json to S3 preview/.  (This in-pipeline rubric REPLACED the
   │      old decoupled two-VM openclaw+hermes review.)  ← English is judged ONCE.
   │
   └─ 7. TRANSLATE-MANY (deterministic) — for each other lang in CRAICGPT_LANGUAGES
          (default en,de,es,it,ja,fr): generate/translate.py translate_paper() turns the
          COMPILED English edition into <lang> (prose only — URLs/images/credits/persona
          kept verbatim; stamps edition.translated_by), structural-validate, publish a
          <lang>/ preview draft. NOT re-researched, NOT re-judged — the translations
          inherit the single English verdict. Images are SHARED (translations carry the
          absolute English image URLs → publish skips re-upload).
   ▼
Narrate EVERY language (AFTER validation) — cli narrate --language <l> (Conductor task
   craicgpt_narrate): per-article readings with Graham & Tom ALTERNATING + the dad↔son podcast
   (verbatim readings + transitional "discussion" banter — UNGATED since 2026-06-10, the
   per-banter rubric gate was too strict; a rambling link is length-guard dropped) + a
   deterministic <180s TL;DR headline bulletin — all topped & tailed by our own 80s call-sign
   jingle (Apple sampled instruments, bounced offline; generate/jingle.py). Voice clones are
   REUSED cross-lingually; a translated edition's podcast/TL;DR open with a spoken
   "machine-translated by <model>" note. Parody items read in their OWN voice clone when
   deployed (else a spoken character intro). Adds audio_url per item + paper["podcast"] +
   paper["podcast_tldr"]. Runs on .75 or the M3 (M3 mlx-audio TTS clone), never the laptop.
   ▼
Publish gate — Conductor cron craicgpt_publish_gate_poll @06–08 UTC → cli gate:
   the single rubric APPROVE verdict + host structural validation + MANDATORY browser-UA
   link-check → promote EN to content/ live, then promote ALL OTHER LANGUAGES on the SAME
   English verdict (_publish_translations_live — additive + isolated; one language failing
   never sinks English) + CloudFront invalidation + frontend sync. The verdict/status
   control-plane is language-neutral. A JUDGEMENT hold (rubric HOLD, structurally valid)
   escalates to Graham as a `decision_needed` ops event (paged on the ONE ops bot) and, if no human directive lands within
   CRAICGPT_HITL_PASSIVE_MINUTES (default 60), is PASSIVELY approved (published) — fenced so
   a structurally-broken edition is never auto-published. Editions are VERSIONED per language:
   <lang>/content/<date>/paper_content.json (latest) + versions/<vid>.json + versions.json.
   ▼
S3 + CloudFront (edge language router) → craicgpt.ie
   English lives at the S3 ROOT (content/…, /index.html); /en/ is a CloudFront ALIAS to it.
   Translations live under a real <lang>/content/… prefix. The CloudFront Function
   (infra/cloudfront/router.js) auto-detects language on a prefix-less request
   (cg_lang cookie → Accept-Language → en) and 302s to /<lang>/, aliases /en/* → /*, and
   rewrites /<lang>/ → /<lang>/index.html. Browser fetches /<lang>/…/paper_content.json.
```

Generation now **judges itself in-pipeline** (the rubric is the last build step), so
the only decoupled hop left is the **publish gate**, which coordinates via S3 state
(status.json / verdict-rubric.json / directive.json) — nothing is physically chained,
so each stage is independently retriable and the gate is idempotent.

---

## Multi-lingual editions (write-once, translate-many)

The paper ships daily in **`CRAICGPT_LANGUAGES`** (default `en,de,es,it,ja,fr` — the
Qwen3-TTS-supported set, so all carry audio). **English is the single editorial source of
truth**: it is researched, written, judged and link-checked **once**. Every other language
is a **translation of the compiled English edition** (`generate/translate.py`), not a fresh
generation — one extra LLM pass over the prose, preserving URLs/images/credits.

- **Storage:** English stays at the existing root (`content/…`, `/index.html`); `/en/` is a
  **CloudFront alias** to it (`infra/cloudfront/router.js`). Translations live under a real
  `<lang>/content/…` prefix with their **own `versions.json`** (`publish._prefix_for` +
  `_write_edition_version(language=…)` — a versioning prefix-collision fix made per-language
  manifests work). **Images are shared** (translations carry the absolute English image URLs
  → `publish._is_local_path` skips re-upload), audio is per-language. New `edition` fields:
  `language`, `available_languages`, `translated_by`.
- **Flow:** `run` writes the English preview, then translates + publishes a preview per
  language (since 2026-12-18 up to `CRAICGPT_TRANSLATE_CONCURRENCY` languages translate at once,
  default 3; publishing and the log stay in language order, `cli._translate_languages`); `narrate --language <l>` adds per-language audio (the voice clones are reused
  cross-lingually; the podcast/TL;DR open with a spoken "machine-translated by `<model>`"
  note); the gate promotes English live, then **all other languages on the single English
  verdict** (`_publish_translations_live` — additive + isolated; a language failing never
  sinks English). Translations are faithful, not re-judged. The verdict/status control-plane
  stays **language-neutral**.
- **Honesty:** translated pages carry a light footer note + a link to the English original,
  and the audio its spoken apology — both naming `edition.translated_by` (the real model).
- **URLs / SEO:** `/en/`, `/de/`, … path prefixes, edge auto-detect (cg_lang cookie →
  Accept-Language → 302), `hreflang` + `x-default`. The CloudFront **Function**
  (`infra/cloudfront/router.js`, viewer-request) does it: 302 a prefix-less request to
  `/<lang>/`, alias `/en/*`→`/*`, rewrite `/<lang>/`→`…/index.html` (OAC→S3 REST origin
  needs this), pass assets/content/media through. Cost ≈ €0 ($0.10/1M, 2M/mo free).
  - **GOTCHA (cost real time):** a raw `set-cookie` HEADER on a function-GENERATED response
    fails CloudFront validation → the redirect **503**s. The fix in `router.js` is the
    response **`cookies`** structure (`{cookies:{cg_lang:{value,attributes}}}`), not a header.
  - **Deployed via AWS CLI, NOT `terraform apply`** (`infra/cloudfront/deploy-router.sh`):
    `terraform/frontend` has no backend → local state, and that state isn't in this checkout,
    so an apply would re-create the live stack. The `.tf` carries the change as a labelled
    NOT-APPLIED note. The put-only `craicgpt-publish` IAM **can't** `CreateFunction` — the
    router deploy uses the **admin** account; see Deployment below.
  - **Code comments stay English**; only LLM prompts, fixed podcast/UI templates and the HTML
    `<head>` are localised.

---

## Key Files

| File | Purpose |
|------|---------|
| `content_pipeline/agent/editor_in_chief.py` | `build_editor_in_chief` (deep agent) + `run_edition` (the harness: research→curate→write→images→compile) |
| `content_pipeline/agent/subagents.py` | deepagents `SubAgent` specs (fun-news / ai-landscape researchers, link-validator) + the Editor-in-Chief prompt |
| `content_pipeline/agent/tools.py` | `@tool`s: `web_search` (Serper.dev), `fetch_page`, `validate_link` — the three actually attached to subagents. `generate_cover_image` and `assign_journalist_voices` are **VESTIGIAL**: attached to nothing, and divergent from the live path (the former bypasses the style rotation and never stamps `_image_style`). Images are generated by the harness, personas by `personas.assign_personas`. |
| `content_pipeline/agent/hitl.py` | OSS human-in-the-loop approval graph — LangGraph `interrupt()` + checkpointer |
| `content_pipeline/agent/trace.py` | `TraceRecorder` + `extract_trace` → `context.agent_trace` for the "Under the Hood" drawer |
| `content_pipeline/agent/cli.py` | CLI entry: `run` / `gate` / `validate` / `verdict` / `consensus` / `override` / … + the gate's link-check |
| `content_pipeline/agent/review.py` | `validate_paper` (structural), verdict exchange, `gate`/`compute_consensus` (default required set = the single `rubric` judge); the HITL **passive-approval** (escalate → auto-publish after `CRAICGPT_HITL_PASSIVE_MINUTES`, fenced by structural validity) + the `force-publish`/`remove-and-publish`/`hold` directives |
| `content_pipeline/agent/rubric_review.py` | `grade_edition`: in-pipeline deepagents **RubricMiddleware** judge on an **independent** local model (`dgx/vllm/qwen4-35b-a3b-nvfp4-low`, the stock Qwen4 on the DGX, since 2026-12-17; Qwen3.8-27B 2026-12-09 to 12-17, qwen3-coder-next before; its one fallback is the M3's stock Qwen4 `m3/llamacpp/qwen4-35b-a3b-q8kxl-low`; an abliterated route is refused as a judge) → `verdict-rubric.json`; replaced the two-VM consensus. (The podcast-banter gate `grade_podcast_script` was REMOVED 2026-06-10 — too strict.) |
| `content_pipeline/agent/publish.py` | S3 publish (preview↔content), versioning, CloudFront invalidation. `publish_paper(language=…)` stores translations under `<lang>/content/…` (English stays at root); each language keeps its own `versions.json` |
| `content_pipeline/generate/writer.py` | Deterministic article writers (AI section, fun story, editor's brief, About page). `_default_generate` now wraps generation in `run_with_fallback(local=write_model M3, fallback=FALLBACK_TEXT_MODEL DGX)` (since 2026-12-09; the boxes were the other way round before) — a failed or unloaded M3 route crosses to the DGX instead of crashing a multi-minute run; translate/brief/about/banter/image gags inherit it |
| `content_pipeline/generate/translate.py` | **Multi-lingual:** `translate_paper(paper, language)` translates a COMPILED English edition's prose into another language on `TRANSLATE_MODEL` (the stock DGX Qwen4 `-low-long` since 2026-12-18; the writer's raw-text path, with its own cross-box net `TRANSLATE_FALLBACK_MODEL`, the M3 Qwen4 `-low-long`), preserving URLs/images/credits/persona; stamps `edition.translated_by` with that route; per-section English fallback on failure. Write-once, translate-many |
| `content_pipeline/agent/i18n_html.py` | **Multi-lingual:** generates `frontend/<lang>/{index,about}.html` from the English templates (translated `<title>`/`<meta>`/`<html lang>` + hreflang + lang-prefixed nav) at deploy time |
| `content_pipeline/generate/images.py` + `image_styles.py` | Image generation + the **daily cartoon rotation** (`style_for_edition`, a day-ordinal cycle so consecutive editions never repeat) + the **render tiers** (`HERO`/`STANDARD`/`THUMBNAIL`, `render_spec_for`; each names its primary + fallback route via `RenderSpec.model`/`.fallback_model`) + **steps per model** (`RouteProfile`/`profile_for`: 2.1 takes the tier's 40, Turbo's 8 are fixed by its sigma schedule so no `steps` is sent, a FLUX rollback keeps 28/20/20) + the **per-image deadline** (`images.image_deadline`) + the **text policy** (`RenderSpec.allows_text` vs `TEXT_STEP_FLOOR=20`) and `negative_prompt_for`. `generate_image`/`save_image` carry `size`/`steps`/`seed`/`negative_prompt` via `extra_body` — the ONLY four parameters the ComfyUI shim honours; anything else is silently ignored and returns a full-cost image with HTTP 200, so verify by wall-clock, never by a 200. The saved filename hashes the prompt **and** the render spec, or a 512px thumbnail collides with a 1024px hero |
| `content_pipeline/generate/image_preflight.py` | The **memory pre-flight** (fleet #219/#222): reads the shim's `/health` (pressure normal, ≥ `IMAGE_PREFLIGHT_MIN_FREE_GB` available, not stuck on a job older than `IMAGE_PREFLIGHT_MAX_JOB_AGE_S`), tolerating absent fields (fleet #230 adds them); waits briefly, then pages `decision_needed` once via `notifications.notify_image_preflight` (SAFE, passive action "proceed") and proceeds. Never raises, never blocks |
| `content_pipeline/generate/image_gag.py` | **The wit.** One small chat→JSON call per article turning the story into a one-line VISUAL GAG for its cartoon. Fail-soft: a failed or blank gag returns `None` and the caller falls back to the literal prompt (an image is required by `validate_paper`; a gag is not). Told the moto vertical, never left to infer it |
| `content_pipeline/generate/audio.py` | Deterministic narration: M3 mlx-audio voice clones (Graham/Tom + parody-persona registry via `has_clone`/`resolve_voice`), chunk→synth→stitch, **per-language** `_phonetic` (the English craic→"crack" / spoken-URL rules must not touch other prose; falls back to the English map) + `chunk_text` splits on CJK sentence punctuation (`。！？`), **mastering chain** (`_rms_normalize` per-chunk leveling → `_crossfade_concat` equal-power seams → `master_wav`: de-box EQ + two-pass EBU-R128 loudness + true-peak limiter; reserved `mode='apple'` Match-EQ seam), multi-voice podcast + 80s call-sign bookend (`render_podcast`) |
| `content_pipeline/generate/jingle.py` | The show's **80s call-sign** sting — our own Am–F–C–G hook voiced through Apple's sampled GM instruments, bounced offline to `assets/jingle_80s_{intro,outro}.wav` (renderer in `jingle_src/`); owned, zero-copyright. The stdlib *Whiskey in the Jar* Karplus-Strong synth remains as a graceful fallback |
| `content_pipeline/generate/podcast_script.py` | Dad↔son podcast script, **one clip per article** (each reader's `pre` link + verbatim reading + `post` hand-off-by-name in ONE TTS piece → far fewer transition seams): clean two-host cold-open (Graham + date, Tom breaks in) + ALTERNATING reads (Graham/Tom) + parody guests framed by FIXED `GUEST_WELCOME`/`GUEST_ACK`/`GUEST_SIGNOFF` templates (seniority host welcomes; guest reads in own voice) + only the host links are gated + Tom's minimal slang (`build_podcast_script`); plus the deterministic **<180s** `build_tldr_script` headline bulletin. **Multi-lingual:** the fixed framing (`_L10N`) + the date phrase are localised per language; a translated edition opens with `translation_preamble` (the spoken "machine-translated by `<model>`" note naming `edition.translated_by`); the TL;DR budget counts **characters** for spaceless CJK (`_CJK_LANGS`) instead of words |
| `content_pipeline/generate/narration.py` | `narrate_paper(paper, language=…)` — the narration step: per-article audio (best-effort, alternating voices) + the podcast (banter UNGATED since 2026-06-10; render failure stays soft) + the deterministic TL;DR bulletin + trace events. **Loops every language** (driven by `language` or `edition.language`); voice clones are reused cross-lingually; the banter is generated in-language per edition |
| `content_pipeline/generate/personas.py` | Parody-journalist roster (assigned day-stable to each fun item) + satire disclaimer + `persona_voice_key` (persona → voice-clone key the narrator resolves) + podcast hand-off helpers (`PERSONA_SENIORITY` / `introducer_for` — younger→Tom, older→Graham — and `real_name` to decode the punny byline) |
| `content_pipeline/research/curation.py` | `curate_candidates`, `validate_source_link` (browser-UA link check), dedupe, diversity |
| `content_pipeline/research/feeds.py` + `ai_sources.py` + `fun_sources.py` | Deterministic RSS/Atom harvest. Fun desk (Craic & Throttle): Irish + British comedians (female-first) + Honda moto channels + Honda-filtered UK bike press (`FUN_FEED_FILTERS`); 24/48/96h freshness ladder, ranked by YouTube view count (`_views`). **The moto vertical:** `MOTO_SOURCES` / `is_moto_source` mark the bike outlets, `MOTO_EXCLUDE_TERMS` drops Honda **car** stories at harvest (RideApart et al. cover cars too), and the flag rides onto each item as `_vertical` so the writer AND the illustrator both know it is a bike |
| `content_pipeline/research/recency.py` | Exclude stories from the last few live editions |
| `content_pipeline/compile.py` | `build_paper` (schema v3) + `build_layout` (interleaves fun among AI shorts) |
| `content_pipeline/providers/litellm.py` | `get_litellm_llm` (ChatOpenAI → LiteLLM proxy) + `run_with_fallback` (local-first → cross-box local; there is no frontier route) |
| `content_pipeline/content_config.py` | All config from env vars; singleton `content_cfg` |
| `content_pipeline/notifications.py` | Edition-lifecycle **ops events** (fleet #206 item 5): `published` → info, `fun_no_comedy`/`translation_degraded` → warn `degraded`, `qc_flagged` → warn `flagged`, `held` → **page** `decision_needed` (+ a `decision` block with the passive window); `image_preflight` → **page** `decision_needed` (SAFE, passive action "proceed" — the M3 render slot looked sick before the images; the run proceeds regardless); `generated` is DROPPED. Posted to the fleet's `ops_event` Conductor workflow (`CONDUCTOR_URL`), once per `(date, event, vid)` via S3 markers. Telegram from here ONLY as the `held` / `image_preflight` page fallback when the lane does not own the page (`lane_owns_page`: not paged, not suppressed as a repeat, not mid-send — i.e. the lane is down/rejected/FAILED/never picked up), on ONE bot (`_channel_targets`: the ops bot if `TELEGRAM_SENTINEL_BOT_TOKEN` is set, else the first agent bot — never both) |
| `frontend/index.html` + `static_assets/{style.css,main.js}` | Tabloid layout, version picker, "Under the Hood" drawer. `main.js` is **i18n**: reads the language from the path (`/<lang>/`), fetches `/<lang>/content/…`, renders the masthead **language switcher** (sets the `cg_lang` cookie) + the translated-page footer note |
| `infra/cloudfront/router.js` + `deploy-router.sh` + `README.md` | **NEW edge language router.** CloudFront **Function** (viewer-request): auto-detect lang on a prefix-less request (cookie→Accept-Language→en, **302**) + alias `/en/*`→`/*` + rewrite `/<lang>/`→`…/index.html`. Carries the **503-cookie gotcha** fix (use the `cookies` structure, not a `set-cookie` header). `deploy-router.sh` ships it via **AWS CLI** (admin creds — the put-only IAM can't `CreateFunction`), **not** `terraform apply` |
| `terraform/frontend/` | IaC for S3, CloudFront, ACM, Route53. The language router is **NOT applied from here** (no backend → local state not in this checkout); `modules/cloudfront/main.tf` carries it as a labelled NOT-APPLIED note — the live router is the AWS-CLI deploy above |

---

## Output JSON Schema (paper_content.json — `pipeline_version: "3.0"`)

```json
{
  "date": "YYYY-MM-DD",
  "generated_at": "ISO8601",
  "pipeline_version": "3.0",
  "edition": { "approved_by": null, "approved_at": null, "language": "en", "available_languages": ["en","de","es","it","ja","fr"], "translated_by": null,
               "cartoon_style": { "name": "beano-comic", "label": "Beano-style British comic" } },
  "editors_brief": { "title": "", "body": "" },
  "ai": {
    "headliner":    { "title": "", "standfirst": "", "body": "", "source_url": "", "image_url": "", "audio_url": "", "_text_model": "", "_image_model": "", "_audio_model": "" },
    "subarticles":  [ { "title": "", "body": "", "source_url": "", "image_url": "", "audio_url": "", "_text_model": "" } ],
    "shorts":       [ { "title": "", "body": "", "source_url": "", "image_url": "", "audio_url": "", "_text_model": "", "_image_model": "", "_image_gag": "", "_image_caption": "", "_image_tier": "thumbnail" } ]
  },
  "fun": [ { "title": "", "body": "", "source_url": "", "source": "<creator credit>", "image_url": "", "audio_url": "", "_text_model": "", "_image_model": "" } ],
  "about": { "title": "", "body": "" },
  "podcast": { "audio_url": "", "transcript": "", "_voices": ["graham","tom"], "_text_model": "", "_tts_model": "" },
  "podcast_tldr": { "audio_url": "", "transcript": "", "_voices": ["graham","tom"], "_kind": "tldr", "_tts_model": "" },
  "layout": ["ai.headliner", "ai.subarticles.0", "ai.shorts.0", "fun.0", "..."],
  "context": { "agent_trace": [ { "kind": "", "name": "", "detail": {} } ], "files": ["..."] }
}
```

Every article now carries `image_url` — **including the 10 AI shorts**, which render as a
floated 512px spot thumbnail (`.card--ai.card--short .card-img`). Illustrated items also carry
the additive `_image_gag` (the visual joke, reused as `image_alt` because it describes what is
actually in the frame), `_image_caption` (the words lettered INTO the picture) and
`_image_tier` (`hero`/`standard`/`thumbnail`). `_image_model` is the route that actually drew
the picture; `_image_fallback_from` (additive, #154) appears only when the tier's primary failed
or hit its deadline and the per-image fallback drew it instead.

> **Supply the caption, never ask for one.** `build_image_prompt` injects the literal string —
> `The words "TASTE THE FUTURE" appear…`. The old clause told the model to letter "the exact
> words in quotes" and gave it none, so it invented letterforms and the 2026-08-26 hero shipped
> `"STEMIVALIINGS MONIS AII APOR!"`. A diffusion model asked to INVENT text produces mush;
> asked to COPY a given string, it renders it. The caption comes from the gag step
> (`image_gag.build_gag`), is validated by `caption_problems`, gets ONE escalated retry, then
> falls back to a wordless picture rather than shipping nonsense.
>
> **Word budgets scale with the canvas** — hero 12, fun 8, shorts 5. Not five everywhere: a
> 13-word headline rendered cleanly at 1024²/28 on 2026-08-26. The policy is model-neutral and
> carried over to Qwen-Image 2.1, which copied supplied captions exactly 4/4 in the fleet #221
> bake-off (Turbo 7/8 — one typo — which is why Turbo is the fallback for the captioned leads).
>
> **No leprechauns.** The gag prompt used to open "an Irish satirical daily" and 4 of 18 gags
> stapled a leprechaun onto stories about chip foundries and funding rounds. The desk's
> Irishness lives in the WRITER's voice, not in every picture.

> **HISTORY — FLUX.2 [dev] was the image route 2026-08-24 → 2026-11-02.** It left the path
> because its 93 GB model set hung while LOADING under M3 memory starvation (10-28, 11-02 —
> fleet #219), not for quality. The two FLUX sections below are kept for their lessons, which
> still apply: keep `cfg` at 1.0 on a guidance-free graph (Qwen-Image 2.1 runs cfg 1.0 too), keep
> every prompt fragment positive, and give every client call an explicit deadline.
>
> **Qwen-Image 2.1 move (#154; fleet #221/#222).** Leads + fun render on `m3/comfy/qwen-image-2.1`
> (40 steps, 148–175s at 1024²); shorts on `m3/comfy/qwen-image-2.1-turbo` (8 fixed steps,
> 34–41s at 1024²). Each is the other's PER-IMAGE fallback, and they share one ~46 GB encoder +
> VAE set, so crossing costs no reload. Each attempt carries its own deadline
> (`images.image_deadline`), so a stuck render costs minutes; `max_retries=0` stays. Diagnose
> by the ComfyUI log on the M3 (`~/Library/Logs/grazlab-comfy/comfyui.err.log`).

> **(History, FLUX) FLUX.2 is guidance-distilled — never raise `cfg`, and never negate.** Two rules that cost
> a full edition on 2026-08-26. (1) The ComfyUI graph must run KSampler `cfg 1.0` with a
> `FluxGuidance` node (3.5) on the positive conditioning. It ran `cfg 4.0` with no FluxGuidance
> at all, which engaged real two-pass CFG on a model built not to need it — **2x the compute**
> (742s → 411s once fixed, grazlab-llm-fleet #166). (2) The Mistral encoder reads English
> negation as things to DRAW — BFL's own example is that "without glasses" renders glasses. Our
> nine-NO text ban coincided with every style candidate rendering a "STOP" sign anyway. Every
> prompt fragment is now positive, and `tests/test_image_pipeline.py` fails on any negation in
> a clause or style descriptor. **A negative prompt is inert here** (no unconditional pass to
> attach one to) — `negative_prompt_for` returns "".

> **(History, FLUX) A silent fallback is a different result, not a degraded one.** `generate_image` falls back
> from `IMAGE_MODEL` to `IMAGE_FALLBACK_MODEL` on ANY exception — including a client timeout. On
> 2026-08-26 the image client had no explicit timeout, so the SDK's 600s default applied against
> a ~720s 28-step flux render: every hero hung up mid-render, fell back to qwen-image, and left
> ComfyUI finishing the abandoned job (it does not cancel) — which then queued the fallback
> behind it AND forced a 93GB model-set swap each way. Two images in 129 minutes; the run was
> terminated. The published pictures were fallback output, so the chosen route never served a
> request and the hero text policy was inert. `IMAGE_REQUEST_TIMEOUT` now covers it, with a test
> asserting it exceeds the slowest tier's `est_seconds`. **Diagnose by the ComfyUI log on the
> M3** (`~/Library/Logs/grazlab-comfy/comfyui.err.log`): ~25 s/it is flux, ~6.3 s/it at 28 steps
> is the fallback. Since #154 the fallback is deliberate and per image, and honest about it:
> `_image_model` is the route that drew it and `_image_fallback_from` names the one that failed.

> **The "literal list of slots" gotcha — it has bitten THREE times.** `publish.py`'s image-upload
> walk, `_trace_images`, and the frontend each hard-code which slots carry an image. Shorts were
> added to all three in 2026-08. A slot missing from the publish walk keeps its local `/tmp` path
> and 404s live; a slot missing from the trace is invisible in Under-the-Hood. Nothing enforces
> that the three lists agree — if a fourth slot type appears, check all of them.

`audio_url` (per item), `podcast` and `podcast_tldr` are **additive and optional** — the narration
step adds them after validation; an edition without audio still validates and renders. The full
show and the TL;DR both top & tail with our own **80s call-sign jingle** (Apple sampled
instruments, bounced offline); `podcast_tldr` is a deterministic, word-budgeted **<180s** two-voice headline bulletin.

Any article may also carry an additive, optional **`_qc`** marker
(`{"flag": "fabrication"|"dead_link"|"language_leak", "reason": "...", "by": "per-article gate"}`). The per-article
gate (`agent/article_review.py::auto_remediate`) is **advisory** (2026-06-19): it never drops an
article or hard-holds the edition — it stamps a flagged story with `_qc`, the edition publishes, the
frontend renders a **quality-control warning banner** (`main.js::qcStamp` + `.qc-stamp`), and a
`warn`/`flagged` ops event (`notifications.notify_flagged`) puts it in Graham's 08:00 digest to spot-check. This replaced the old promote-then-floor
hard-hold that blacked out the whole multilingual edition over one fabricated headliner.

`language_leak` (2026-12-05) is the deterministic third flag: Qwen4, the writer, sometimes glues
a Chinese word into prose in another language (`Warmwasser制备`; QwenLM/Qwen4#15: 4 answers in
120 on the stock DGX route, 10 in 120 on the abliterated writer with thinking off, fleet catalog). `article_review.language_leaks` flags an article with a word, in any of
its prose fields (title, standfirst, body, byline, satire disclaimer), where a Han ideograph
touches a Latin letter or a digit of a Latin word. English is checked inside `auto_remediate`;
each translation (never re-judged) by `cli._flag_translation_leaks`, which stamps the article.
In `cmd_run` the words join that language's note in the edition's `translation_degraded` event.
When a `remove-and-publish` re-translates the cleaned edition straight to live
(`_publish_translations_live`), the re-translation is checked too and the leaks go out as a
separate `translation_degraded` event with no vid: once per date, and beside `cmd_run`'s.
Advisory on every path, including when the check itself crashes: it logs and the edition
publishes unflagged.
Japanese is skipped: Han beside Latin is ordinary there. Not covered: the editor's brief, the
About page, the podcast banter. Known limits: a hyphen-joined leak (`KI-模型`) passes, and a
brand really written that way (`小米SU7`) is flagged.

Counts (resolved): **1 headliner + 2 subarticles + 10 shorts** (AI) + **up to 5 fun**
— all 18 illustrated. 
(a thin pool publishes short — the fun desk never holds the paper). Each
fun item is **either credited** (`source` = creator name, no disclaimer) **or parody**
(`satire_disclaimer`) — never neither (enforced by `review.validate_paper`).
Live editions are stored at `s3://<bucket>/content/<YYYY>/<MM>/<DD>/paper_content.json`
(latest) plus immutable `versions/<vid>.json` + a `versions.json` manifest.

---

## Code Style Conventions

- **Python 3.11+**, type hints throughout, Pydantic where structured output helps.
- **Heavy comments** — this is a tutorial codebase. Comments starting with `# TUTORIAL:`
  explain a LangChain / deepagents concept. **Do NOT remove them.**
- **Deterministic vs LLM** — if a shell-script/pure-function can do it (dedupe, filter,
  diversity, snapping URLs), do it in the harness, not the agent. Tools are for live
  judgment (search, fetch, validate, image).
- **Factory functions** for models (`get_litellm_llm`), never module-level singletons.
- **Env-var driven config** (`content_config.py`); never hardcode keys or bucket names.
- **Integrity over output** — when sources are too thin / search degraded, **HOLD**
  (`EditionHeld`) and alert; never fabricate stories or URLs to fill the gap.
- **Honest attribution** — `run_with_fallback` records which model actually ran; the
  published "_text_model"/"_image_model" reflect reality.

---

## What NOT to do

- Do NOT resurrect the v2 comparator: `content_pipeline/{agents,chains,prompts,publisher,tools}/`
  and `providers/{claude,gemini,lmstudio}.py` are dead leftovers — the live pipeline is
  `content_pipeline/agent/` + `generate/` + `research/` + `providers/litellm.py`.
- Do NOT remove `# TUTORIAL:` comments — they are the educational value.
- Do NOT hardcode API keys, bucket names, or engine URLs — route models by NAME through
  LiteLLM; read everything else from env.
- Do NOT weaken the publish gate's link-check to an allowlist. It validates with a real
  browser User-Agent (so it agrees with generation and isn't fooled by bot-blocking
  hosts like CNBC/OpenAI); an invented URL still 404s. Keep generation and the gate on
  the **same** `validate_source_link`.
- Do NOT treat the root `test_*.py` as live tests (stale Lambda-era). Real tests live in `tests/`.
- Do NOT commit `.env` files.
- Do NOT send temperature 0 (or any hand-picked sampling) to a Qwen4 or DeepSeek route, and do
  NOT turn its thinking off to save time. See "Using DeepSeek and Qwen4" below.
- Do NOT make an abliterated route (the DeepSeek writer, anything `-unc`) a judge: both judges
  refuse one (`providers/litellm.refuse_abliterated_judge`).

---

## Using DeepSeek and Qwen4 (the writer and the judge)

**Since 2026-12-17 craicgpt writes on the ABLITERATED DeepSeek V4.1 Flash 1214 and judges on the
stock Qwen4** (Graham's decision: content generation on the abliterated model, validation on
Qwen4 on the DGX; keyless for now). `m3/mlxserve/deepseek-v4.1-flash-1214-unc` is DeepSeek V4.1 Flash with its refusals removed, on
mlx-serve on the M3 (`:8094`). It is the research brain and the writer: it writes every
published English word (articles, fun stories, image gags, brief, About, banter); its `-long` twin
wrote the translations until 2026-12-18, when they moved to the stock DGX Qwen4 `-low-long`. The
"generated by" stamp names it. The abliterated Qwen4
(`m3/mlxserve/qwen4-35b-a3b-unc-8bit`) held the job from 2026-12-09 until its route was switched
off on 2026-12-17.

What the DeepSeek route takes (fleet research #319, `docs/research/dsv41-reasoning-effort.md` in
`grazlab-llm-fleet`; all applied by route NAME in `providers/litellm.py`):

- **Sampling: temperature 1.0, top_p 1.0** (the card's one set; `DEEPSEEK_SAMPLING`), whatever the
  call site asks. Never temperature 0. `is_deepseek_route`: the name contains `deepseek`.
- **Effort in words only**: `low`, `high`, `xhigh`. mlx-serve ignores an integer and thinks at its
  default (high) instead; `medium` is not a DeepSeek level. The bare name pins none, so
  `thinking_policy` asks it for `low`, the level this pipeline's writer has always run at.
- **`max_tokens` ≥ 32,768** (`DEEPSEEK_MIN_MAX_TOKENS`, applied in `thinking_policy` and in
  `get_litellm_llm`). The card asks for ≥ 256K or none; a small cap returns reasoning and no answer.
- **The proxy falls it back to `dgx/vllm/qwen4-35b-a3b-nvfp4-low`**, the same route as
  `FALLBACK_TEXT_MODEL`, the writer's in-app net (`run_with_fallback` logs when it is used). Read
  `x-litellm-attempted-fallbacks` to know which model answered a call. The brain, an agent loop,
  has no in-app net.
- **`-long`** is the proxy's 1800 s, no-retry envelope: the client waits as long
  (`LONG_MIN_TIMEOUT_S`) and does not retry either. Not a default here since 2026-12-18: on it
  each translation took 19-40 min.
- **Keyless**: any LAN machine can unload it; the writer then crosses to the DGX.
- **It shares the M3 with the images**, so a render slows it.
- Smoke test 2026-12-17, direct to `:8094` at `low`: a `json_schema` article in 6.5 s (153
  reasoning tokens), two structured `web_search` tool calls in 2.5 s.

The stock names are the way back: one env line each (`WRITE_MODEL=` / `BRAIN_MODEL=`
`dgx/vllm/qwen4-35b-a3b-nvfp4-low`). The translator is already the stock DGX Qwen4 (`-low-long`)
since 2026-12-18.

Qwen4-35B-A3B is the fleet's primary on both boxes since 2026-12-05. Source of truth: the
fleet catalog (`catalog/models.yaml` in `grazlab-llm-fleet`) and the model card,
<https://huggingface.co/Qwen/Qwen4-35B-A3B>. Everything below is applied in ONE file,
`content_pipeline/providers/litellm.py`, by route NAME; a call site only names a route.

**Routes this repo uses.** The name carries the thinking level and the envelope:

| Name | Level | Used here for |
|---|---|---|
| `dgx/vllm/qwen4-35b-a3b-nvfp4-low` | pinned low | `JUDGE_MODEL` (both judges, since 2026-12-17) and `FALLBACK_TEXT_MODEL` (the writer's net since 2026-12-09; the writer and brain before). The proxy falls it back to `m3/llamacpp/qwen4-35b-a3b-q8kxl-low` |
| `m3/llamacpp/qwen4-35b-a3b-q8kxl-low` | pinned low | `JUDGE_FALLBACK_MODEL` (both judges' one in-app fallback, since 2026-12-17) |
| `dgx/vllm/qwen4-35b-a3b-nvfp4-low-long` | pinned low, 1800 s | `TRANSLATE_MODEL` (since 2026-12-18) |
| `m3/llamacpp/qwen4-35b-a3b-q8kxl-low-long` | pinned low, 1800 s | `TRANSLATE_FALLBACK_MODEL` (the translator's one in-app fallback, the other box, since 2026-12-18) |
| `…-high` | pinned high | not a default. For an interactive or multi-turn agent; the card says low effort fails more often there |
| the bare name | the engine's default (high) for a caller that sends no level; a caller's keys pass through, and `thinking_policy` here sends it `low` | probes and evals only |
| any of them + `-long` | same level, the proxy's 1800 s no-retry envelope | long jobs (the translator and its fallback, above); the client waits 1800 s on any `-long` name and does not retry |

Switching level is one env line and no code: `BRAIN_MODEL=dgx/vllm/qwen4-35b-a3b-nvfp4-high`
(or `WRITE_MODEL=…`). `thinking_policy` reads the level off the name.

**Sampling is the model card's, never the call site's** (`sampling_for`, applied inside
`get_litellm_llm`, so every text call gets it):

| Mode | When | Sent |
|---|---|---|
| Thinking | any pinned name, the bare name with thinking left on | `temperature: 1.0`, `top_p: 0.95` |
| Non-thinking | the bare name with `enable_thinking: false`; any name with a top-level `reasoning_effort: "none"` (it overrides the name's level; nothing here sends it) | `temperature: 0.7`, `top_p: 0.8`, `presence_penalty: 1.5` |

- **There is no temperature-0 mode.** A judge, gate or JSON step that passes `temperature=0`
  gets the card's set when its model is Qwen4 (both judges' call sites ask for 0; the default
  judges are Qwen4, so neither gets it). `CONTENT_TEMPERATURE` and the writer's retry nudge do
  not reach Qwen4 or DeepSeek either. Every other model keeps exactly what its call site sent.
- `top_k`, `min_p` and the repetition penalty are the engines' defaults already (the card's
  values) and are not sent: they are not OpenAI-standard keys.
- "Is Qwen4" = the name contains `qwen4` (`is_qwen4_route`). Flash-Next's retired name is no
  longer shimmed (2026-12-17): an env naming it should name `dgx/vllm/qwen4-35b-a3b-nvfp4-low`.

**Levels.** `xhigh`, `high`, `low`. `medium`, `minimal` and `max` are an HTTP 400 on both
engines; the card's `off` is a 400 on the DGX (the fleet's measurement; send `none`).
Thinking off is a top-level `reasoning_effort: "none"`. A level together with
`enable_thinking: false` is a 400 on vLLM and a 500 on llama.cpp. A pinned name drops a
caller's `chat_template_kwargs`; a caller's top-level `reasoning_effort` overrides the name,
so `thinking_policy` always sends a pinned name's own level (and `low` to a bare name). With
thinking off Qwen4 got a simple arithmetic puzzle wrong that it gets right at low: leave it on.

**Reasoning shares `max_tokens`.** Budget for it: a thinking route gets `+2048`
(`THINKING_REASONING_TOKENS`, sized at low) and a 360 s client timeout floor, both keyed on
`LLM_THINKING_MODELS`. Never shrink a budget on a Qwen4 call. `preserve_thinking` is on by
default: a framework that can should pass the assistant's `reasoning_content` back in
multi-turn history (nothing here plumbs it).

**Known defect.** Qwen4 sometimes glues a Chinese word into prose in another language
(QwenLM/Qwen4#15: 4 answers in 120 on the stock DGX route, 10 in 120 on the abliterated Qwen4 with
thinking off, not measured at `low`). Qwen4 now writes only when DeepSeek falls back; DeepSeek's
own leak rate is not measured. Since 2026-12-18 Qwen4 translates every non-English edition, so the
leak is back on the translation path; `cli._flag_translation_leaks` flags each one. The per-article gate flags it (`language_leak`, advisory); see
"Output JSON Schema" above.

**The judge is a different model, on purpose.** Since 2026-12-17 `JUDGE_MODEL` is the stock
Qwen4 `dgx/vllm/qwen4-35b-a3b-nvfp4-low` on the DGX: a different family and a different box from
the DeepSeek writer (Graham: validation on Qwen4). Both judges (the edition rubric and the
per-article check) fall back ONCE to `JUDGE_FALLBACK_MODEL`, the same stock Qwen4 on the M3,
`m3/llamacpp/qwen4-35b-a3b-q8kxl-low`; it no longer follows `FALLBACK_TEXT_MODEL`, which is the
judge itself now. **A judge is never an abliterated build**: `_grade_once` and
`_grade_articles_once` call `refuse_abliterated_judge`, so a misconfigured `JUDGE_MODEL` naming
the writer raises inside the attempt and the fallback grades; both failing HOLDs the edition.

Trade-offs accepted:
- both judges take the Qwen4 card's sampling (thinking at low, temperature 1.0), so a regrade
  can flip;
- the judge is also the writer's fallback: when DeepSeek fell back, the judge grades its own
  model's prose;
- worst case to a HOLD: the judge's attempts, then the fallback's, each at a 360 s floor;
- the proxy may fail the DGX judge over to the M3 Qwen4 under the judge's name, so the in-app
  fallback asks that model again (`x-litellm-attempted-fallbacks` says when it happened).

History: Qwen3.8-27B (M3 :8086) judged from 2026-12-09 to 2026-12-17, coder-next before it. On the
live 2026-12-09 edition the stock Qwen4 `-low` approved the edition (`satisfied`, 14 s) and passed
all 18 articles (22 s) when Qwen3.8-27B was made unavailable.

---

## Environment Variables

All config is in `content_pipeline/content_config.py` (defaults match the grazlab
catalog). On the host they live in `/etc/craicgpt.env`. Key ones:

> **Verify routes against the proxy, not against this table.** Three sources of truth drift
> independently: these defaults, prod `/etc/craicgpt.env` on `.75`, and the fleet's
> `docs/provisioning/craicgpt-deploy.md`. In Aug 2026 prod was ahead of both. Check with
> `curl -s $LITELLM_BASE_URL/models -H "Authorization: Bearer $LITELLM_API_KEY"`.
> The proxy serves **local routes only** — there is no frontier fallback anywhere in this
> system, and `claude-sonnet-4-6` was always a dead route (HTTP 400).

| Variable | Required | Default |
|----------|----------|---------|
| `LITELLM_BASE_URL` | No | `https://llm.grazlab.thescriptingpaddy.com/v1` |
| `LITELLM_API_KEY` | No | `sk-no-key-required` |
| `BRAIN_MODEL` (research; the multi-turn agent) | No | `m3/mlxserve/deepseek-v4.1-flash-1214-unc` (the abliterated DeepSeek V4.1 Flash, 2026-12-17; no in-app net, the proxy falls it back to the stock DGX Qwen4 `-low`). The stock way back: `dgx/vllm/qwen4-35b-a3b-nvfp4-low`, or `-high` for the higher level |
| `WRITE_MODEL` (prose + banter + gags + brief) | No | `m3/mlxserve/deepseek-v4.1-flash-1214-unc` (the abliterated DeepSeek V4.1 Flash on the M3, Graham 2026-12-17; `FALLBACK_TEXT_MODEL` is its in-app net, the proxy falls it back to the same route) |
| `TRANSLATE_MODEL` (translations) | No | `dgx/vllm/qwen4-35b-a3b-nvfp4-low-long` (the stock DGX Qwen4 at low on the proxy's 1800 s envelope, 2026-12-18; was the DeepSeek writer's `-long` twin; the client waits 1800 s, no retry). `edition.translated_by` names it |
| `TRANSLATE_FALLBACK_MODEL` (the translator's one fallback) | No | `m3/llamacpp/qwen4-35b-a3b-q8kxl-low-long` (the stock M3 Qwen4, the other box, 2026-12-18). Never DeepSeek, never abliterated |
| `JUDGE_MODEL` (both judges: the edition rubric and the per-article check) | No | `dgx/vllm/qwen4-35b-a3b-nvfp4-low` (the stock Qwen4 on the DGX, 2026-12-17; was `m3/mlx/qwen3.8-27b-8bit`). Never an abliterated build: both judges refuse one |
| `JUDGE_FALLBACK_MODEL` (both judges' one fallback) | No | `m3/llamacpp/qwen4-35b-a3b-q8kxl-low` (the stock Qwen4 on the M3, 2026-12-17; no longer follows `FALLBACK_TEXT_MODEL`). Both judges failing HOLDs the edition |
| `CONTENT_TEMPERATURE` (a text call that names no temperature) | No | `0.8`. Does not reach a Qwen4 or DeepSeek route, which gets its model card's sampling by name ("Using DeepSeek and Qwen4" above) |
| `IMAGE_MODEL` (hero + fun) | No | `m3/comfy/qwen-image-2.1` (40 steps; 148–175s at 1024²) |
| `IMAGE_FALLBACK_MODEL` (hero + fun, per image) | No | `m3/comfy/qwen-image-2.1-turbo` (fixed 8 steps; shares 2.1's encoder + VAE, so no reload) |
| `IMAGE_THUMBNAIL_MODEL` (the 10 shorts) | No | `m3/comfy/qwen-image-2.1-turbo` (Graham, 2026-11-02; ~30s at 768²) |
| `IMAGE_THUMBNAIL_FALLBACK_MODEL` | No | `m3/comfy/qwen-image-2.1` |
| `IMAGE_DEADLINE_FACTOR` / `IMAGE_DEADLINE_FLOOR_S` | No | `2.5` / `240` — per-image deadline = max(factor × the route's `est_seconds`, floor), then the other model gets that image |
| `IMAGE_REQUEST_TIMEOUT` | No | `1800` — the client CEILING (each request carries the shorter per-image deadline). **Must exceed the slowest render.** The openai SDK defaults to 600s and to `max_retries=2`; both are overridden in `images.py` |
| `IMAGE_SHIM_HEALTH_URL` | No | `http://192.168.50.206:8084/health` (memory pre-flight) |
| `IMAGE_PREFLIGHT_MIN_FREE_GB` / `IMAGE_PREFLIGHT_MAX_JOB_AGE_S` / `IMAGE_PREFLIGHT_WAIT_S` | No | `86` (the ~46 GB 2.1 set + 40) / `600` / `180` |
| `AUDIO_TTS_BASE_URL` (narration; M3 mlx-audio direct) | No | `http://192.168.50.206:8081/v1` |
| `AUDIO_TTS_MODEL` (voice clone) | No | `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` |
| `GRAHAM_REF_AUDIO` / `TOM_REF_AUDIO` (M3-side ref WAVs) | No | `/Users/graz/ai-models/voice-ref/{graham,tom}/ref.wav` |
| `ENABLE_NARRATION` | No | `true` |
| `CRAICGPT_LANGUAGES` (multi-lingual: the daily set) | No | `en,de,es,it,ja,fr` |
| `CRAICGPT_SOURCE_LANGUAGE` (always generated natively; the rest are translations) | No | `en` |
| `CRAICGPT_TRANSLATE_CONCURRENCY` (languages translated at once, in `run` and a remove-and-publish re-translation) | No | `3`, clamped to 1..6; `1` = one language after another. Only the translate call runs in parallel; validation, leak check, publish and log stay in language order. Measured 2026-12-18: see PR "translate the languages in parallel" |
| `FALLBACK_TEXT_MODEL` (local cross-box; the writer's fallback) | No | `dgx/vllm/qwen4-35b-a3b-nvfp4-low` (stock Qwen4, 2026-12-09; MUST accept `response_format: json_schema` — the 3.6 route stalls, it does not error). Since 2026-12-17 the same route as the judge |
| `LLM_THINKING_MODELS` (routes that think; all others send `enable_thinking: false`) | No | every Qwen4 and DeepSeek name: `dgx/vllm/qwen4-35b-a3b-nvfp4`, `m3/llamacpp/qwen4-35b-a3b-q8kxl`, each bare, `-high` and `-low`, each with its `-long` twin; `m3/mlxserve/deepseek-v4.1-flash-1214-unc` bare and `-long` (it pins no level, so it is asked for `low`). The level follows the route name (`-high` / `-low`; a bare name gets `low`) — `providers/litellm.thinking_policy`; `""` = none. A thinking route also gets +2048 `max_tokens` and a ≥360 s client timeout, so a route missing from this list loses both (DeepSeek keeps its 32,768 `max_tokens` floor either way) |
| `SERPER_API_KEY` | Yes (web_search) | — |
| `MIN_AI_SOURCES` (hard floor) / `MIN_FUN_SOURCES` (target only since 2026-06-11) | No | `11` / `4` |
| `AI_FEED_HOURS` | No | `48` |
| `S3_BUCKET` | Yes (publish) | `craicgpt-ie-production` |
| `CLOUDFRONT_DISTRIBUTION_ID` | Yes (live publish) | — |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | Yes (publish) | sourced from 1Password `op://AgentCredentials/AWS craicgpt-publish IAM` by `deploy_frontend.sh` (fully-qualified; ambient fallback) |
| `CONDUCTOR_URL` (the fleet's `ops_event` lane) | No | `http://192.168.50.75:8080/api` |
| `CRAICGPT_OPS_PAGE_WAIT` (seconds `notify_held` waits for the lane's verdict before its one-bot fallback) | No | `20` |
| `TELEGRAM_SENTINEL_BOT_TOKEN` (the ops bot — the fallback target) / `TELEGRAM_OPENCLAW_BOT_TOKEN` / `TELEGRAM_HERMES_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | No | — |

---

## Deployment

The engine runs on the **Conductor host `.75`** (`conductor.grazlab`). It is a plain
`/opt/craicgpt.ie` git checkout on branch **`grazzer`** with its own `.venv`, pulling
over **public HTTPS** — so the deploy is just:

```bash
# on .75
git -C /opt/craicgpt.ie pull          # <-- this IS the deploy; the worker shells out per task
```

No service restart is needed for **engine code** (the Conductor worker spawns a fresh
`python -m content_pipeline.agent.cli …` per task — it picks up the new checkout each run).
The autonomous schedule (`craicgpt_daily_0500` @05:00 generate-and-judge,
`craicgpt_publish_gate_poll` @06–08, UTC) does the rest — the rubric judge now runs
**in-pipeline** at generation time, so the old agent-VM `craicgpt-review.timer` is retired.
The daily workflow `craicgpt_daily_content` (v3) chains **generate → narrate → gate**.

### Text routes in prod (2026-12-17: the DeepSeek writer + the Qwen4 judge) — the env moves WITH the merge

`/etc/craicgpt.env` on `.75` pins `WRITE_MODEL`, `BRAIN_MODEL` and `JUDGE_MODEL` itself (set on
2026-12-09 to the abliterated Qwen4 and the Qwen3.8-27B), and env beats the default. The
abliterated Qwen4 route was switched off on 2026-12-17, so until the env moves the 05:00 run
researches on a dead route. Only once the proxy serves `m3/mlxserve/deepseek-v4.1-flash-1214-unc` (+ `-long`), after the merge
and before 05:00 UTC, back the file up and then:

- delete the `WRITE_MODEL`, `BRAIN_MODEL` and `JUDGE_MODEL` lines (or set the first two to
  `m3/mlxserve/deepseek-v4.1-flash-1214-unc` and `JUDGE_MODEL` to `dgx/vllm/qwen4-35b-a3b-nvfp4-low`);
- delete any `JUDGE_FALLBACK_MODEL`, `TRANSLATE_MODEL` or `LLM_THINKING_MODELS` line, so the
  code's defaults hold (an old `LLM_THINKING_MODELS` would drop DeepSeek's thinking level);
- a `FALLBACK_TEXT_MODEL` line, if any, must name `dgx/vllm/qwen4-35b-a3b-nvfp4-low`;
- no line may name `qwen3.8` or `qwen4-35b-a3b-unc-8bit`
  (`grep -nE 'qwen3\.8|unc-8bit' /etc/craicgpt.env` prints nothing).

The worker reads the file at every task and pulls this branch first: no restart.

2026-12-18: translations moved to the DGX Qwen4. `TRANSLATE_MODEL` and `TRANSLATE_FALLBACK_MODEL`
stay unset there, so the code's defaults (`dgx/…-low-long`, `m3/llamacpp/…-low-long`) hold
(`sudo grep -c '^TRANSLATE_' /etc/craicgpt.env` prints 0).

### Text routes in prod (the abliterated Qwen4 + the Qwen3.8-27B judge, 2026-12-09) — history

`/etc/craicgpt.env` on `.75` pins `WRITE_MODEL`, `BRAIN_MODEL` and `JUDGE_MODEL` itself, and env
beats the default. After the merge: set `WRITE_MODEL` and `BRAIN_MODEL` to
`m3/mlxserve/qwen4-35b-a3b-unc-8bit` and `JUDGE_MODEL` to `m3/mlx/qwen3.8-27b-8bit` (or delete
the three lines). Leave `FALLBACK_TEXT_MODEL`, `JUDGE_FALLBACK_MODEL` and `LLM_THINKING_MODELS` unset so
the code's defaults hold; a `JUDGE_FALLBACK_MODEL` line found there (it would pin the old
coder-next) is deleted. The worker reads the file at every task: no restart. Back the file up
first.

### Text routes in prod (Qwen4, 2026-12-05) — history

(Read on `.75` 2026-12-09: the env had moved to `dgx/vllm/qwen4-35b-a3b-nvfp4-low`, so no env names the
retired Flash-Next route any more and `_RETIRED_THINKING_ROUTES` can go in its own change; it went on 2026-12-17.)

Qwen4-35B-A3B replaced Qwen3.8-Flash-Next as the fleet's primary. The code defaults name
`dgx/vllm/qwen4-35b-a3b-nvfp4-low`, but `/etc/craicgpt.env` on `.75` sets `WRITE_MODEL` and
`BRAIN_MODEL` itself (to the retired `dgx/vllm/qwen3.8-flash-next-fp4`, as of 2026-12-05), and
env beats the default. That file does not set `LLM_THINKING_MODELS`, so the code's default set
is the one in force: the retired name stays in it (`_RETIRED_THINKING_ROUTES` in
`providers/litellm.py`) and that is what keeps the 05:00 run's `+2048` headroom and 360 s timeout
until the env moves. To finish the move: set both keys to the new name (or delete them), THEN
remove `_RETIRED_THINKING_ROUTES`. Not the other way round.

### Image routes in prod (#154) — the env must move WITH the merge

`/etc/craicgpt.env` on `.75` pinned `IMAGE_MODEL=m3/comfy/flux-2-dev` until the Qwen-Image 2.1 move.
Env beats the code default, so leaving that line puts FLUX back in front of the leads and fun
desk (with Turbo now as its fallback — a 93 GB model-set swap mid-edition, the #219 failure).
Delete the line (or set `IMAGE_MODEL=m3/comfy/qwen-image-2.1`) in the same window the PR merges,
and only once the fleet serves `m3/comfy/qwen-image-2.1-turbo` (grazlab-llm-fleet #230). Check
the routes with `curl -s $LITELLM_BASE_URL/models -H "Authorization: Bearer $LITELLM_API_KEY"`.

### The reader-facing frontend deploy (`deploy_frontend.sh`)

`./deploy_frontend.sh` regenerates the per-language HTML shells, syncs `frontend/` → the S3
bucket (excluding the pipeline-owned `content/*`/`preview/*`, with `Cache-Control: no-cache`
so a deploy is not held stale in the browser), and invalidates CloudFront. The **daily publish
gate also syncs `frontend/`**, so the shell is redeployed on every live edition — a manual run
is only for an out-of-cycle frontend change.

**Credentials are sourced from 1Password — the Agent Credentials vault** — so an unattended
service-account token can resolve them. One item, **`AWS craicgpt-publish IAM`**, carries the
access key (`username`), secret (`credential`), `s3 bucket`, `region` and `cloudfront distribution
id`; the deploy reads them with a **fully-qualified** reference, e.g.
`op read "op://AgentCredentials/AWS craicgpt-publish IAM/username"`.

> **GOTCHA — a service account MUST fully-qualify the vault.** An unqualified
> `op://<item>/<field>` fails with *"a vault query must be provided when this command is called by
> a service account"*. Always `op://<vault>/<item>/<field>`. (The old `.env` used unqualified
> refs — which is why unattended deploys broke.) Override the item with `CRAICGPT_OP_ITEM`.

If 1Password is unreachable the script falls back to an optional `.env`, then to the **ambient
AWS credentials** (as the geek + paddy deploys use). The same principle holds for the other
properties: deploy creds should live in the Agent Credentials vault (`AWS geek-worker IAM`, …),
always fully-qualified.

### Agents read JSON, not pages (2026-10-05)

`/content/latest.json` (and `/<lang>/content/latest.json`) is the agent entry point: written by
`publish._write_latest_pointer` on every live publish, monotonic on date (a backfill never drags
it back), `Cache-Control: no-cache`. `frontend/llms.txt` and each page's
`<link rel="alternate" type="application/json">` advertise it (`i18n_html` rewrites the href per
language). Keep the pointer's fields stable — add, don't rename.

### GOTCHA — the publish gate re-syncs `frontend/`, so a stale `.75` checkout REVERTS the live shell

The publish gate (`cli gate` → `cmd_gate`, `content_pipeline/agent/cli.py`; the sync is
`content_pipeline/agent/frontend.py::sync_frontend`) re-uploads `frontend/` to S3 after every live
edition, to keep the shell in lockstep with the repo. It syncs from the **`.75` checkout
`/opt/craicgpt.ie`** — so if that checkout is BEHIND `grazzer`, the nightly gate publishes a **stale
`frontend/` and REVERTS live frontend changes** (incident **2026-09-14**: `/opt/craicgpt.ie` sat 16
commits behind and the 06:35 UTC gate wiped the shipped modern shell + edition-nav).

- **Fixed 2026-09-14 (fleet):** every `craicgpt_*` worker task now `git pull --ff-only`s
  `/opt/craicgpt.ie` before it shells out (`grazlab-llm-fleet`
  `conductor/workers/craicgpt/worker.py::_git_pull_engine`), so generate + the gate + its frontend
  re-sync stay current with `grazzer` automatically.
- **Rule:** a frontend change is not shipped until it is **merged to `grazzer`** — a laptop
  `./deploy_frontend.sh` alone is live only until the next publish (which re-syncs from the now
  auto-pulled `/opt/craicgpt.ie`). Merge first. This is **unique to craic**: geek + paddy deploy the
  frontend straight from the laptop and their Conductor workers only write `content/*`, so nothing
  reverts them.

### CRITICAL GOTCHA — two SEPARATE worker services on `.75` (this cost real debugging time)

There are **two** Conductor worker systemd units on `.75`. They are NOT interchangeable:

| Service | Runs | Owns | Code lives at |
|---------|------|------|---------------|
| **`grazlab-fleet-worker-conductor.service`** | `python -m conductor.workers.fleet_worker` | the **craicgpt** tasks: `craicgpt_generate_daily`, `craicgpt_narrate`, `craicgpt_publish_gate` | `/home/ubuntu/grazlab-llm-fleet` |
| `conductor-workers.service` | `/opt/conductor-workers/workers.py` | the **vault-provision** worker (proxmox / vault tasks) — **no craicgpt** | `/opt/conductor-workers/` |

- **Engine code** (this repo, what the craicgpt task *shells out to*): `git -C /opt/craicgpt.ie pull` — no restart (a fresh subprocess per task).
- **Fleet worker code** (the task wrappers / shell-outs themselves, in `grazlab-llm-fleet`):
  the running `fleet_worker` process **holds the old code in memory** until restarted, so a
  change there is `git -C /home/ubuntu/grazlab-llm-fleet pull` **+**
  `sudo systemctl restart grazlab-fleet-worker-conductor.service`. Restarting
  `conductor-workers.service` does **nothing** for craicgpt — it's the wrong service.
- **Task-defs / workflows** are (re)registered with
  `CONDUCTOR_URL=http://192.168.50.75:8080/api python3 conductor/register-workflow.py`
  (in `grazlab-llm-fleet`). Conductor **API :8080**, **UI :5000**.

### GOTCHA — an expired `*.grazlab` wildcard cert blanks the WHOLE paper (incident 2026-10-24/25)

Every LLM call in this engine goes through the LiteLLM proxy at
`https://llm.grazlab.thescriptingpaddy.com` — nginx on `.75` terminating TLS with the
`*.grazlab.thescriptingpaddy.com` Let's Encrypt wildcard (`/etc/nginx/tls/conductor.{crt,key}`,
shared with the Conductor vhost). When that cert **expired at 02:03 UTC on 2026-10-24**, the 05:00
run still "completed": the deep agent produced nothing (candidates = raw RSS harvest), the writer's
per-item calls all failed fast and fail-soft (`1 headliner + 0 subs + 0 shorts`, headliner `{}`),
no images were generated, the rubric judge returned `grader_error`, translations degraded to
English — yet **narration worked**, because the TTS client talks to the M3 over plain HTTP and
never touches the proxy. The gate correctly hard-held both drafts (structurally invalid, passive
approval fenced). The site sat on the 23rd for two days.

- **Signature:** `curl -sI "$LITELLM_BASE_URL/models"` → curl exit **60** (`certificate has expired`)
  while every engine answers directly (`http://192.168.50.13:8003/v1/models`, `…206:8085-8087`).
  In the draft trace: no `write_todos`/subagent events, `write_ai_section` in < 90 s, no
  `generate_image` events, `judge_model` = the fallback route with "grader returned no evaluation".
- **Why it wasn't renewed:** it WAS — `cert-renew-daily` issued a new cert into Vault on 2026-09-24,
  then its 1Password mirror step failed and blocked the deploy fan-out, so nginx never got it
  (claude_proxmox_setup#34). `grazlab_fleet_status` even reported the expired cert as `ok`.
- **Fix (one-off, done 2026-10-25):** pull `kv/certs/wildcard-grazlab` from Vault with the worker's
  AppRole, install to `/etc/nginx/tls/`, `nginx -t && systemctl reload nginx`; same for Vault's own
  listener (`/opt/vault/tls`, HUP reload) and Proxmox (`tls-deploy-proxmox` workflow).
- **Structural fix** is the self-healing control-plane map, grazlab-llm-fleet#185 (sentinel checks
  live-vs-Vault cert expiry, auto-deploys from Vault as a SAFE action).
- **Rule of thumb:** when every LiteLLM-routed stage dies at once and direct-HTTP stages live,
  suspect the proxy's TLS before any model.

### Reaching the lab from off-site (WireGuard, 2026-10-25)

The lab (`192.168.50.x`) egresses via **Starlink** (CGNAT, address changes daily — no inbound).
The WireGuard server (`10.6.0.1`) sits on the house's **BT line** (`192.168.1.151`, public
endpoint on BT). The tunnel must be **split**: `AllowedIPs = 10.6.0.0/24, 192.168.50.0/24`,
`MTU = 1280`, **no** `DNS` line (grazlab names resolve publicly to their private addresses).
Never add `192.168.1.0/24` (it collides with most remote LANs and steals the local default route)
and never `0.0.0.0/0` (pushes the whole internet through the BT line; large TLS flows stall).
Then `make agent-up` in scripting-paddy-skills loads the fleet key for `.75/.74/.206/.13`.

### The CloudFront language router (deploy via AWS CLI, not Terraform)

The `/en/`, `/de/`, … edge router (`infra/cloudfront/router.js`) is deployed **imperatively**:

```bash
# on a box with the ADMIN AWS account (creds pulled inline from 1Password — never printed).
cd infra/cloudfront
./deploy-router.sh                                   # build + publish the function (safe)
DIST_ID=E1DJEM9WBUG1C1 ./deploy-router.sh --attach   # also wire it onto the default behavior
```

- **NOT `terraform apply`:** `terraform/frontend` has no backend → local state, and that
  state isn't in this checkout → an apply would re-create the live stack. The `.tf`
  (`modules/cloudfront/main.tf`) carries the change as a labelled **NOT-APPLIED** note.
- **IAM:** the put-only `craicgpt-publish` user **can't** `CreateFunction`, so the deploy
  uses the **admin** account. The pipeline role itself got an added inline policy
  **`craicgpt-router-mgmt`** (CloudFront function lifecycle + get/update the specific
  distribution `E1DJEM9WBUG1C1`) so it can manage the router for invalidations/lifecycle.
- The **503-cookie gotcha** (raw `set-cookie` header on a generated response → CloudFront
  validation failure) is already fixed in `router.js` (the `cookies` structure). Verify with
  `curl -sI https://craicgpt.ie/ | grep -i location` → `/en/` (or the detected language).

**Frontend:** `aws s3 sync frontend/ s3://craicgpt-ie-production/ --delete` (the publish
gate also syncs `frontend/` after each live publish so the shell never lags the content).
The per-language HTML shells (`frontend/<lang>/{index,about}.html`) are (re)generated from the
English templates by `python -m content_pipeline.agent.i18n_html frontend` before the sync.

**Infrastructure:** `cd terraform/frontend && terraform init && terraform plan && terraform apply`
— **but mind the local-state caveat above**; the live stack was applied from another host, so
this checkout has no state for it and the language router is deployed by the AWS-CLI script, not here.

---

## Tutorial Documentation

See `docs/` for the deep-agent tutorial (rewritten for v3):

1. `docs/01-overview.md` — Architecture and quick start
2. `docs/02-lcel-and-chains.md` — LCEL, structured output, and local-first fallback
3. `docs/03-langgraph-workflow.md` — `create_deep_agent`, the research/write harness, HITL & trace
4. `docs/04-multi-provider-setup.md` — One LiteLLM proxy, the grazlab fleet, `run_with_fallback`
5. `docs/05-tools-and-agents.md` — `@tool`, deepagents `SubAgent` delegation, deterministic-vs-LLM
6. `docs/06-narration-and-audio.md` — the narration pass: deterministic TTS + the (ungated) dad↔son podcast
7. `docs/07-multilingual.md` — write-once translate-many, the CloudFront language router, deploy & ops
