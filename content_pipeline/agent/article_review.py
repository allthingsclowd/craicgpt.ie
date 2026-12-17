"""
content_pipeline/agent/article_review.py
=========================================
PER-ARTICLE fabrication grading — the half the edition-level rubric can't do.

The edition rubric (:mod:`rubric_review`) returns ONE verdict for the whole paper:
when an article hallucinates, the *entire* edition is held (2026-06-15: a fabricated
headliner held a paper whose shorts + fun were all fine). This module grades each
article INDEPENDENTLY for fabrication so the gate can FLAG the bad ones with a visible
quality-control stamp and still publish — advisory since 2026-06-19 (geek parity):
nothing is dropped and the edition is never hard-held over a flagged article.

Split, per ``deciding-deterministic-vs-llm``:
  * DEAD-LINK / structural hallucination → caught deterministically elsewhere
    (``cli._check_links`` + ``review.validate_paper``); no LLM needed.
  * LANGUAGE LEAK (a Chinese word glued into prose in another language — a known
    defect of the Qwen4 writer) → a regex, :func:`language_leaks`; no LLM needed.
  * CONTENT fabrication (real-looking live source, invented claims presented as
    fact) → needs the judge to READ each article. That is this module.

One BATCHED judge call (not N) returns the list of fabricated layout refs, so the
call count stays bounded (the gemma-490-call runaway lesson). Local-first via the
grazlab LiteLLM proxy with a cross-box local fallback. Since 2026-12-17 the judge is the
stock Qwen4 `-low` on the DGX and its fallback the same model on the M3; both think at `low`
and their reasoning arrives apart from the content (the stock Qwen4 on the live 2026-12-09
edition: ok, 18 articles, 22 s). An abliterated route (the DeepSeek writer) is refused as a
judge (providers/litellm.refuse_abliterated_judge) and the fallback grades instead.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Optional

from content_pipeline.agent.rubric_review import _clip, _host
from content_pipeline.content_config import content_cfg
from content_pipeline.providers.litellm import (
    get_litellm_llm,
    refuse_abliterated_judge,
    run_with_fallback,
    thinking_policy,
)

logger = logging.getLogger(__name__)

# Conservative by design — mirrors the edition rubric's "when in doubt, PASS". We
# only ever DROP an article on a clear, on-its-face fabrication; a false drop loses
# a good story, a false keep ships a hallucination, so we bias toward keeping unless
# the judge is confident.
#
# GROUNDED (2026-06-17): each article is preceded by its GROUND TRUTH — the
# code-verified, link-validated research it was written from (the OKF bundle). The
# judge checks the prose against THAT, not its training data, so a true-but-recent
# story (e.g. a fresh acquisition newer than the model's cutoff) is no longer
# false-flagged. Phrased to match geek's research/article_gate.py.
_FABRICATION_PROMPT = (
    "You are CraicGPT's fact-integrity sub-editor. Below are today's articles, each "
    "tagged with a [ref] and, where available, preceded by its GROUND TRUTH — the "
    "code-verified, link-validated research the article was written from. The ground "
    "truth is AUTHORITATIVE: its events are REAL and its source resolves, even if they "
    "are newer than anything you have seen — never question whether a story 'really "
    "happened' when its ground truth backs it.\n\n"
    "Flag an article ONLY if its prose CONTRADICTS or INVENTS BEYOND its ground truth: "
    "a named event, product, order, quote or figure that the ground truth does not "
    "support, presented as factual news. Do NOT flag an article merely because you "
    "cannot personally verify it, because it is brief, or because it is light satire "
    "that is obviously comedic (a [marked parody] item is never a fabrication). When "
    "in doubt, DO NOT flag it.\n\n"
    "Reply with JSON ONLY, no prose, in exactly this shape:\n"
    '{\"fabricated\": [{\"ref\": \"<the ref>\", \"reason\": \"<one short clause>\"}]}\n'
    "If nothing is clearly fabricated, reply {\"fabricated\": []}.\n\n"
    "ARTICLES:\n"
)


def _okf_ground_truth_index(paper: dict) -> dict[str, str]:
    """Map each article's ``source_url`` → a compact GROUND TRUTH string built from the
    OKF bundle riding on ``paper["edition"]["okf"]`` (concept ``resource`` == the
    article's ``source_url``). Empty when no bundle is present (ungrounded fallback).
    Mirrors geek's ``research/article_gate.py:_ground_truth``."""
    data = (paper.get("edition") or {}).get("okf")
    if not data:
        return {}
    from content_pipeline.okf import bundle_from_json

    try:
        concepts = bundle_from_json(data).concepts
    except Exception:  # noqa: BLE001 — grounding is best-effort, never sink the gate
        return {}
    index: dict[str, str] = {}
    for c in concepts:
        if not c.resource:
            continue
        parts = [p for p in [c.title, f"source: {c.resource}", (c.body or "").strip()] if p]
        index[c.resource] = " | ".join(parts[:2]) + ("\n" + parts[2] if len(parts) > 2 else "")
    return index


def article_refs(paper: dict) -> list[str]:
    """Every gradeable article's canonical layout ref, in reading order."""
    ai = paper.get("ai") or {}
    refs: list[str] = []
    if ai.get("headliner"):
        refs.append("ai.headliner")
    refs += [f"ai.subarticles.{i}" for i in range(len(ai.get("subarticles") or []))]
    refs += [f"ai.shorts.{i}" for i in range(len(ai.get("shorts") or []))]
    refs += [f"fun.{i}" for i in range(len(paper.get("fun") or []))]
    return refs


def _labelled_view(paper: dict, *, budget: int = 12000) -> str:
    """One labelled block per article, each preceded by its OKF GROUND TRUTH (when the
    research bundle is on the paper) so the judge checks the prose against the
    code-verified research rather than its training data:
    ``[ref] TITLE — src=host\\nGROUND TRUTH: …\\nARTICLE: BODY``. Fun items note their
    parody flag (comedic ≠ fabrication)."""
    from content_pipeline.compile import resolve_ref

    ground = _okf_ground_truth_index(paper)
    lines: list[str] = []
    for ref in article_refs(paper):
        it = resolve_ref(paper, ref) or {}
        tag = ""
        if ref.startswith("fun.") and it.get("satire_disclaimer"):
            tag = " [marked parody]"
        gt = ground.get(it.get("source_url", ""))
        truth = f"GROUND TRUTH: {gt}\n" if gt else ""
        lines.append(
            f"[{ref}] {_clip(it.get('title'), 140)} — src={_host(it.get('source_url'))}{tag}\n"
            f"{truth}ARTICLE: {_clip(it.get('body'), 320)}"
        )
    view = "\n\n".join(lines)
    return view if len(view) <= budget else view[: budget - 1] + "…"


def _extract_json_obj(text: str) -> Optional[dict]:
    """Pull the JSON object out of a model reply (tolerates a reasoning preamble /
    ```json fences). Returns None if no parseable object with a 'fabricated' key."""
    if not text:
        return None
    # Prefer a fenced block, else the last balanced {...} containing "fabricated".
    candidates = re.findall(r"\{.*\}", text, re.DOTALL)
    for cand in reversed(candidates):
        try:
            obj = json.loads(cand)
        except Exception:  # noqa: BLE001 — try the next candidate
            continue
        if isinstance(obj, dict) and "fabricated" in obj:
            return obj
    return None


def _grade_articles_once(model_name: str, view: str) -> Optional[dict]:
    """ONE batched grading pass on ``model_name`` → parsed JSON dict (or None).

    Monkeypatched in tests. Thinking follows ``thinking_policy`` (off, so the reply is
    clean JSON — except on a thinking route, whose reasoning the engine returns apart).
    Temperature 0 is for the judge's own model; if ``model_name`` is a Qwen4 route the
    factory sends the model card's sampling instead (Qwen4 has no temperature-0 mode).
    An abliterated route (the DeepSeek writer) raises here, so the fallback grades."""
    refuse_abliterated_judge(model_name)
    extra_body, max_tokens = thinking_policy(model_name, content_cfg.max_tokens)
    llm = get_litellm_llm(
        model_name,
        temperature=0,
        max_tokens=max_tokens,
        extra_body=extra_body,
    )
    resp = llm.invoke(_FABRICATION_PROMPT + view)
    text = getattr(resp, "content", None) or str(resp)
    return _extract_json_obj(text)


def grade_articles(paper: dict, *, judge_model: Optional[str] = None,
                   fallback_model: Optional[str] = None) -> dict:
    """Grade each article for fabrication. Returns
    ``{"fabricated_refs": [ref], "by_ref": {ref: reason}, "judge_model": route,
    "ok": bool}``.

    ``ok`` is False if NO judge produced a usable verdict — the caller must then
    fail safe (treat as a hard hold; don't publish an ungraded edition). Only refs
    that exist in the paper are returned (a hallucinated ref from the judge is
    ignored)."""
    judge = judge_model or content_cfg.judge_model
    fallback = fallback_model or content_cfg.judge_fallback_model
    view = _labelled_view(paper)
    valid_refs = set(article_refs(paper))

    try:
        result = run_with_fallback(
            lambda m: _grade_articles_once(m, view),
            local_model=judge,
            fallback_model=fallback,
            validate=lambda o: isinstance(o, dict) and "fabricated" in o,
        )
    except Exception as exc:  # noqa: BLE001 — both judges failed → fail safe
        logger.error("[article-review] no usable per-article verdict: %s", exc)
        return {"fabricated_refs": [], "by_ref": {}, "judge_model": judge, "ok": False}

    by_ref: dict[str, str] = {}
    for entry in (result.output or {}).get("fabricated") or []:
        ref = (entry or {}).get("ref")
        if ref in valid_refs:
            by_ref[ref] = (entry or {}).get("reason") or "fabricated claim"
    logger.info("[article-review] judge=%s flagged %d/%d articles: %s",
                result.model_used, len(by_ref), len(valid_refs), sorted(by_ref))
    return {
        "fabricated_refs": sorted(by_ref),
        "by_ref": by_ref,
        "judge_model": result.model_used,
        "ok": True,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Language leak: a CJK word glued into non-CJK prose (deterministic)
# ─────────────────────────────────────────────────────────────────────────────
# Qwen4, the writer since 2026-12-05, now and then drops a Chinese word into prose in
# another language, glued to the word it replaces part of: ``Warmwasser制备``, ``esas隆``,
# ``messager编码`` (QwenLM/Qwen4#15; 4 answers in 120 on the DGX route, fleet catalog).
# The translations are written by that model and are not re-judged: the structural and
# coverage checks count their fields, and nothing else reads their prose.
#
# The signature is a Han ideograph TOUCHING the Latin word it belongs to, and only that
# is flagged: a word that holds a Latin letter, in which a Han character sits against a
# Latin letter or a digit (``GPT4制备``). A Chinese name quoted on its own — "DeepSeek
# (深度求索)" — is legitimate copy on an AI desk and passes, as does a date ("2026年").
# Ported from grazlab-llm-fleet's evals/lang-leak/run.py, which flags any foreign-script
# word; narrowed here because this gate reads real news, not a probe.
#
# KNOWN LIMITS, accepted because the flag is advisory: a leak joined by a hyphen
# (``KI-模型``) passes, and a brand that really is written this way (``小米SU7``) is flagged.
_LATIN = "A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024F"
_HAN = "\u3400-\u4DBF\u4E00-\u9FFF"
_HAS_LATIN_RE = re.compile(f"[{_LATIN}]")
_GLUED_HAN_RE = re.compile(f"[{_LATIN}0-9][{_HAN}]|[{_HAN}][{_LATIN}0-9]")
# Languages where Han beside Latin is ordinary writing ("AI技術"): never checked. `zh` is
# not published today, but CRAICGPT_LANGUAGES is an env list and translate.py knows it.
_HAN_NATIVE_LANGUAGES = frozenset({"ja", "zh"})
# Every prose field the writer or the translator produces for an article (translate.py's
# _HEAD_FIELDS / _AI_FIELDS / _FUN_FIELDS).
_LEAK_FIELDS = ("title", "standfirst", "body", "byline", "satire_disclaimer")
_MAX_WORDS_SHOWN = 3


def glued_han_words(text: object) -> list[str]:
    """The whitespace-delimited words of ``text`` that hold a Latin letter and in which
    a Han ideograph touches a Latin letter or a digit. ``text`` is NFC-normalised first,
    so a decomposed accent does not hide a leak; each word is clipped to 40 chars. Empty
    for anything that is not a string."""
    if not isinstance(text, str):
        return []
    return [w[:40] for w in unicodedata.normalize("NFC", text).split()
            if _HAS_LATIN_RE.search(w) and _GLUED_HAN_RE.search(w)]


def language_leaks(paper: dict, language: Optional[str] = None) -> dict[str, list[str]]:
    """Map each article ref with a glued Han word in one of its prose fields
    (:data:`_LEAK_FIELDS`) → those words. ``language`` defaults to
    ``paper["edition"]["language"]``, then to the source language. Always empty for a
    language that writes in Han (ja, zh)."""
    from content_pipeline.compile import resolve_ref

    lang = (language or (paper.get("edition") or {}).get("language")
            or content_cfg.source_language)
    if lang in _HAN_NATIVE_LANGUAGES:
        return {}
    out: dict[str, list[str]] = {}
    for ref in article_refs(paper):
        it = resolve_ref(paper, ref) or {}
        words = [w for f in _LEAK_FIELDS for w in glued_han_words(it.get(f))]
        if words:
            out[ref] = words
    return out


def _shown(words: list[str]) -> str:
    return ", ".join(f"“{w}”" for w in words[:_MAX_WORDS_SHOWN])


def _leak_reason(words: list[str]) -> str:
    """The ``_qc.reason`` a reader sees on one leaking article."""
    return f"stray Chinese text in the prose: {_shown(words)}"


def describe_leaks(leaks: dict[str, list[str]]) -> str:
    """One line naming each leaking article and its words, for a log or an ops event."""
    return "stray Chinese text in " + ", ".join(
        f"{ref} ({_shown(words)})" for ref, words in sorted(leaks.items()))


def _qc_marker(flag: str, reason: str) -> dict:
    """The additive ``_qc`` marker the frontend renders as a quality-control banner."""
    return {"flag": flag, "reason": reason, "by": "per-article gate"}


def stamp_language_leaks(paper: dict, language: Optional[str] = None) -> dict[str, list[str]]:
    """Stamp ``paper`` IN PLACE with a ``language_leak`` ``_qc`` marker on each leaking
    article and return :func:`language_leaks`. For a TRANSLATED edition, which never
    passes through :func:`auto_remediate`.

    A translation is a copy of the English paper, so it arrives carrying English's
    stamps. A ``language_leak`` stamp describes the English text and is cleared first; a
    ``fabrication`` / ``dead_link`` stamp describes the story and is kept (it outranks a
    leak on the same article). Any other ``_qc`` value, well-formed or not, is left
    exactly as it came."""
    from content_pipeline.compile import resolve_ref

    for ref in article_refs(paper):
        it = resolve_ref(paper, ref)
        qc = it.get("_qc") if isinstance(it, dict) else None
        if isinstance(qc, dict) and qc.get("flag") == "language_leak":
            del it["_qc"]
    leaks = language_leaks(paper, language)
    for ref, words in leaks.items():
        it = resolve_ref(paper, ref)
        if isinstance(it, dict) and "_qc" not in it:
            it["_qc"] = _qc_marker("language_leak", _leak_reason(words))
    return leaks


def qc_flags(paper: dict) -> dict[str, dict]:
    """Map each article ref carrying a ``_qc`` quality-control marker → that marker.
    Used by the harness to alert + trace what the advisory gate stamped."""
    from content_pipeline.compile import resolve_ref

    out: dict[str, dict] = {}
    for ref in article_refs(paper):
        it = resolve_ref(paper, ref) or {}
        qc = it.get("_qc")
        if isinstance(qc, dict):
            out[ref] = qc
    return out


def auto_remediate(paper: dict, *, link_ok=None, grade=None,
                   judge_model: Optional[str] = None,
                   fallback_model: Optional[str] = None) -> dict:
    """The per-article gate — ADVISORY since 2026-06-19 (geek parity).

    It NO LONGER drops articles, promotes a replacement headliner, or hard-holds the
    edition. The old hard-hold path could sink the WHOLE multilingual edition over a
    single fabricated headliner: the pipeline emits exactly ``num_ai_subarticles``
    subarticles, which equals ``review.MIN_SUBARTICLES``, so promoting one to replace a
    fabricated lead dropped the desk below its floor and hard-held — mathematically
    guaranteed (the 2026-06-19 blackout). Graham ruled: publish the edition with a
    visible QUALITY-CONTROL stamp on each flagged article rather than suppressing it —
    transparency over a frozen front page.

    For every flagged article it attaches an additive ``_qc`` marker (``{"flag":
    "fabrication"|"dead_link"|"language_leak", "reason": str, "by": "per-article gate"}``)
    that the frontend renders as a warning banner, then ALWAYS returns::

        {"action": "publish", "paper": annotated, "flagged": [refs],
         "by_ref": {ref: reason}, "reasons": [...], "graded": bool}

    ``graded`` is False only when no judge produced a verdict (an infra failure): the
    edition still publishes — UNflagged for fabrication — and the caller alerts, rather
    than the whole paper sinking over an infra blip. Nothing here is dropped, so the
    structural floors can never be breached by the gate. ``link_ok``/``grade`` are
    injectable for offline tests."""
    import copy

    from content_pipeline.compile import resolve_ref

    if link_ok is None:
        from content_pipeline.research.curation import validate_source_link as link_ok
    paper = copy.deepcopy(paper)

    flags: dict[str, dict] = {}

    # 1. Deterministic: dead/unreachable source links (the cheap hallucination net).
    for ref in article_refs(paper):
        url = (resolve_ref(paper, ref) or {}).get("source_url")
        if url and not link_ok(url):
            flags[ref] = {"flag": "dead_link", "reason": "source link unreachable"}

    # 1b. Deterministic: a Chinese word glued into the prose (QwenLM/Qwen4#15). A dead
    #     link on the same article outranks it; one stamp per article. Best-effort like
    #     the rest of the gate: a crash in this check must never cost the edition.
    try:
        for ref, words in language_leaks(paper).items():
            flags.setdefault(ref, {"flag": "language_leak", "reason": _leak_reason(words)})
    except Exception as exc:  # noqa: BLE001 — advisory: log it and publish unflagged
        logger.warning("[article-review] language-leak check failed, skipped: %s", exc)

    # 2. LLM: per-article content fabrication (a fabrication outranks a dead-link flag).
    grade_fn = grade or (lambda p: grade_articles(
        p, judge_model=judge_model, fallback_model=fallback_model))
    g = grade_fn(paper)
    graded = bool(g.get("ok", True))
    if graded:
        for ref in g.get("fabricated_refs", []):
            flags[ref] = {"flag": "fabrication",
                          "reason": g.get("by_ref", {}).get(ref, "fabricated claim")}

    # 3. Stamp each flagged article with an additive _qc marker — never drop it, never
    #    re-order. The structure is untouched, so the structural floors cannot be
    #    breached by the gate; the UI renders a quality-control warning on the stamp.
    for ref, info in flags.items():
        it = resolve_ref(paper, ref)
        if it is not None:
            it["_qc"] = _qc_marker(info["flag"], info["reason"])

    reasons = [f"flagged {ref} ({flags[ref]['flag']}): {flags[ref]['reason']}"
               for ref in sorted(flags)]
    if not graded:
        reasons.append("per-article fabrication grade unavailable — published unflagged")
    return {
        "action": "publish",
        "paper": paper,
        "flagged": sorted(flags),
        "by_ref": {r: info["reason"] for r, info in flags.items()},
        "reasons": reasons,
        "graded": graded,
    }
