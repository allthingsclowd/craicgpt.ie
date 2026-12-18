"""Translations run in parallel (Graham, 2026-12-18).

Since 2026-12-18 the translator is the stock Qwen4 on the DGX (`-low-long`), about 8 min a
language one at a time, five languages a morning. vLLM on the DGX runs 16 sequences, so
`CRAICGPT_TRANSLATE_CONCURRENCY` (default 3, clamped to 1..6) languages translate at once;
1 is the old sequential loop. Only the translate call runs in the pool: validation, the
leak check, publishing, the draft file and the printed lines stay in language order on the
calling thread, so no S3 client and no shared dict is touched from two threads, and the log
reads the same whatever order the languages finish in. One language failing still never
sinks the others.
"""

import argparse
import copy
import threading
import time

import pytest


def _paper():
    from content_pipeline import compile as cc

    ai = {
        "headliner": {"title": "Head", "body": "b", "source_url": "https://x/h",
                      "image_url": "https://x/i"},
        "subarticles": [{"title": f"Sub{i}", "body": "b", "source_url": f"https://x/s{i}",
                         "image_url": "https://x/i"} for i in range(2)],
        "shorts": [{"title": f"Short{i}", "body": "b", "source_url": f"https://x/k{i}"}
                   for i in range(8)],
    }
    fun = [{"title": f"Fun{i}", "body": "b", "source_url": f"https://x/f{i}",
            "image_url": "https://x/i", "source": "Creator"} for i in range(4)]
    return cc.build_paper("2026-12-18", "t", ai=ai, fun=fun)


LANGS = ["en", "de", "es", "it"]


class _Tracker:
    """A stub translate_paper that records how many calls overlap. With ``barrier`` it
    waits until that many calls are in flight at once (a sequential loop times out)."""

    def __init__(self, *, barrier=None, fail=(), delay=None):
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0
        self.barrier = threading.Barrier(barrier, timeout=10) if barrier else None
        self.fail = set(fail)
        self.delay = delay or {}

    def __call__(self, paper, lang):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.barrier is not None:
                self.barrier.wait()
            time.sleep(self.delay.get(lang, 0.01))
            if lang in self.fail:
                raise RuntimeError(f"{lang} exploded")
            out = copy.deepcopy(paper)
            out["edition"]["language"] = lang
            return out
        finally:
            with self.lock:
                self.active -= 1


def _run(monkeypatch, tmp_path, tracker, concurrency):
    """Drive the real cmd_run translation loop with every side effect stubbed. Returns
    ``(publish_order, notified)``."""
    from content_pipeline.agent import cli, editor_in_chief, publish, review
    from content_pipeline.generate import translate

    order, notified = [], []

    def _publish(paper, date_iso, *, live=False, language=None):
        order.append(language or "en")
        return f"{language or 'en'}/preview"

    monkeypatch.setattr(editor_in_chief, "run_edition", lambda *a, **k: _paper())
    monkeypatch.setattr(publish, "publish_paper", _publish)
    monkeypatch.setattr(translate, "translate_paper", tracker)
    monkeypatch.setattr(translate, "translation_coverage",
                        lambda src, out: {"ratio": 1.0, "translated": 1, "total": 1})
    monkeypatch.setattr(review, "validate_paper", lambda paper, **k: {"valid": True})
    monkeypatch.setattr(cli, "_announce_safe", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_write_rubric_verdict_safe", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_notify_safe", lambda event, date, **kw: notified.append((event, kw)))
    monkeypatch.setattr(cli, "_draft_path",
                        lambda date, lang=None: str(tmp_path / f"draft_{lang or 'en'}.json"))
    monkeypatch.setattr(cli.content_cfg, "languages", LANGS)
    monkeypatch.setattr(cli.content_cfg, "translate_concurrency", concurrency)
    args = argparse.Namespace(date="2026-12-18", publish_draft=True, no_recency=False,
                              out=str(tmp_path / "en.json"))
    assert cli.cmd_run(args) == 0
    return order, notified


# ── The setting ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw, expected", [
    (None, 3), ("1", 1), ("2", 2), ("6", 6), ("0", 1), ("-4", 1), ("9", 6), ("many", 3), ("", 3),
])
def test_the_concurrency_setting_defaults_to_3_and_is_clamped_to_1_6(monkeypatch, raw, expected):
    from content_pipeline.content_config import ContentConfig

    if raw is None:
        monkeypatch.delenv("CRAICGPT_TRANSLATE_CONCURRENCY", raising=False)
    else:
        monkeypatch.setenv("CRAICGPT_TRANSLATE_CONCURRENCY", raw)
    assert ContentConfig().translate_concurrency == expected


# ── cmd_run ───────────────────────────────────────────────────────────────────
def test_cmd_run_translates_the_languages_concurrently(monkeypatch, tmp_path):
    tracker = _Tracker(barrier=3)        # a sequential loop never gets three in at once
    order, notified = _run(monkeypatch, tmp_path, tracker, concurrency=3)
    assert tracker.peak == 3
    assert order == LANGS                # English first, then every language, in order
    assert [e for e, _ in notified if e == "translation_degraded"] == []


def test_concurrency_1_is_the_sequential_loop(monkeypatch, tmp_path):
    tracker = _Tracker()
    order, _ = _run(monkeypatch, tmp_path, tracker, concurrency=1)
    assert tracker.peak == 1
    assert order == LANGS


def test_output_is_in_language_order_whatever_finishes_first(monkeypatch, tmp_path, capsys):
    # de takes longest, it is quickest: publishing and printing still go de, es, it.
    tracker = _Tracker(delay={"de": 0.3, "es": 0.15, "it": 0.01})
    order, _ = _run(monkeypatch, tmp_path, tracker, concurrency=3)
    assert order == LANGS
    lines = [ln for ln in capsys.readouterr().out.splitlines() if "translated draft [" in ln]
    assert [ln.split("[", 1)[1][:2] for ln in lines] == ["de", "es", "it"]


def test_one_language_failing_never_sinks_the_others(monkeypatch, tmp_path):
    tracker = _Tracker(fail={"es"})
    order, notified = _run(monkeypatch, tmp_path, tracker, concurrency=3)
    assert order == ["en", "de", "it"]
    degraded = [kw["degraded"] for e, kw in notified if e == "translation_degraded"]
    assert degraded == [{"es": "failed: es exploded"}]


# ── _publish_translations_live (a remove-and-publish re-translates) ─────────────
def _retranslate(monkeypatch, tracker, concurrency):
    from content_pipeline.agent import cli
    from content_pipeline.generate import translate

    order = []

    def _publish_live(date_iso, paper, *, note=None, language=None):
        order.append(language)
        return 0

    monkeypatch.setattr(translate, "translate_paper", tracker)
    monkeypatch.setattr(cli, "_publish_paper_live", _publish_live)
    monkeypatch.setattr(cli, "_notify_safe", lambda *a, **k: None)
    monkeypatch.setattr(cli.content_cfg, "languages", LANGS)
    monkeypatch.setattr(cli.content_cfg, "translate_concurrency", concurrency)
    result = cli._publish_translations_live("2026-12-18", retranslate_from=_paper())
    return result, order


def test_a_remediation_re_translates_concurrently(monkeypatch):
    tracker = _Tracker(barrier=3)
    result, order = _retranslate(monkeypatch, tracker, concurrency=3)
    assert tracker.peak == 3
    assert result == {"de": "published", "es": "published", "it": "published"}
    assert list(result) == order == ["de", "es", "it"]


def test_a_remediation_language_failing_never_sinks_the_others(monkeypatch):
    tracker = _Tracker(fail={"de"}, delay={"it": 0.2})
    result, order = _retranslate(monkeypatch, tracker, concurrency=3)
    assert list(result) == ["de", "es", "it"]
    assert result["de"].startswith("skipped: ") and "de exploded" in result["de"]
    assert result["es"] == result["it"] == "published"
    assert order == ["es", "it"]


def test_promoting_staged_drafts_does_not_translate(monkeypatch):
    # The ordinary gate path promotes drafts: no translate call, no pool needed.
    from content_pipeline.agent import cli
    from content_pipeline.generate import translate

    def _never(*a, **k):
        raise AssertionError("translate_paper called on the promote path")

    monkeypatch.setattr(translate, "translate_paper", _never)
    monkeypatch.setattr(cli, "_load_draft", lambda date, lang=None: _paper())
    monkeypatch.setattr(cli, "_publish_paper_live", lambda *a, **k: 0)
    monkeypatch.setattr(cli, "_notify_safe", lambda *a, **k: None)
    monkeypatch.setattr(cli.content_cfg, "languages", LANGS)
    monkeypatch.setattr(cli.content_cfg, "translate_concurrency", 3)
    assert cli._publish_translations_live("2026-12-18") == {
        "de": "published", "es": "published", "it": "published"}


def test_an_early_exit_cancels_the_languages_still_queued(monkeypatch):
    # An interrupt or an early return in the caller must not sit through every queued
    # translation (~8 min each) before the process can stop.
    from content_pipeline.agent import cli
    from content_pipeline.generate import translate

    tracker = _Tracker(delay={"de": 0.05, "es": 0.3, "it": 0.3, "ja": 0.3, "fr": 0.3})
    monkeypatch.setattr(translate, "translate_paper", tracker)
    monkeypatch.setattr(cli.content_cfg, "translate_concurrency", 1)
    started = time.monotonic()
    for item in cli._translate_languages(_paper(), ["de", "es", "it", "ja", "fr"]):
        assert item[0] == "de"
        break                                 # the caller stops after the first language
    assert time.monotonic() - started < 0.9   # es may finish; it, ja and fr never start
    time.sleep(0.5)
    assert tracker.peak == 1
