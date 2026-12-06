"""Smoke tests for the CLI parser (no agent run)."""

import json

import pytest

from content_pipeline.agent.cli import build_parser


def test_run_subcommand_parses_with_defaults():
    args = build_parser().parse_args(["run"])
    assert args.command == "run"
    assert args.dry_run is False


def test_run_accepts_date_and_dry_run():
    args = build_parser().parse_args(["run", "--date", "2026-06-02", "--dry-run"])
    assert args.date == "2026-06-02"
    assert args.dry_run is True


def test_run_accepts_publish_draft():
    args = build_parser().parse_args(["run", "--date", "2026-06-02", "--publish-draft"])
    assert args.publish_draft is True


def test_run_accepts_no_recency_override():
    # Operator override to force a fresh same-day version when the news pool is thin.
    args = build_parser().parse_args(["run", "--date", "2026-06-02", "--no-recency"])
    assert args.no_recency is True
    # default off — the daily run keeps the recency de-dup
    assert build_parser().parse_args(["run"]).no_recency is False


def test_approve_requires_date():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["approve"])  # --date required


def test_publish_requires_date_and_draft():
    args = build_parser().parse_args(["publish", "--date", "2026-06-02", "--draft", "/tmp/d.json"])
    assert args.draft == "/tmp/d.json"


# --- HITL override / remediate / directive ----------------------------------
def test_override_parses_with_publish_and_by():
    a = build_parser().parse_args(
        ["override", "--date", "2026-06-03", "--publish", "--by", "graham via openclaw"])
    assert a.command == "override" and a.publish is True and a.by == "graham via openclaw"


def test_remediate_requires_drop():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["remediate", "--date", "2026-06-03"])  # --drop required


def test_remediate_parses_multiple_drops():
    a = build_parser().parse_args(
        ["remediate", "--date", "2026-06-03", "--drop", "china", "--drop", "war"])
    assert a.drop == ["china", "war"]


def test_directive_parses_clear():
    a = build_parser().parse_args(["directive", "--date", "2026-06-03", "--clear"])
    assert a.command == "directive" and a.clear is True


def test_regrade_parses():
    a = build_parser().parse_args(["regrade", "--date", "2026-06-19"])
    assert a.command == "regrade" and a.republish is True
    a = build_parser().parse_args(["regrade", "--date", "2026-06-19", "--no-republish", "--vid", "v1"])
    assert a.republish is False and a.vid == "v1"


def test_cmd_regrade_runs_the_real_judge_and_writes_verdict(monkeypatch, tmp_path, capsys):
    """regrade re-runs grade_edition on the existing draft (no re-research) and writes
    the verdict the gate reads — exit 0 on APPROVE, 2 on HOLD."""
    from content_pipeline.agent import cli

    draft = {"date": "2026-06-19", "ai": {"headliner": {"title": "h"}}, "fun": [], "edition": {}}
    written = {}
    monkeypatch.setattr(cli, "_load_draft", lambda date, language=None: draft)
    monkeypatch.setattr(cli, "_draft_path", lambda date, language=None: str(tmp_path / "d.json"))
    monkeypatch.setattr(cli, "_status_vid", lambda date: "vidX")
    monkeypatch.setattr("content_pipeline.agent.rubric_review.grade_edition",
                        lambda paper: {"verdict": "APPROVE", "reasons": [], "judge_model": "j"})
    monkeypatch.setattr("content_pipeline.agent.publish.publish_paper",
                        lambda paper, date, live=False, **kw: "preview/key")
    monkeypatch.setattr(cli, "_write_rubric_verdict_safe",
                        lambda date, paper, vid=None: written.update(date=date, vid=vid,
                                                                     verdict=paper["edition"]["rubric"]["verdict"]))

    rc = cli.cmd_regrade(build_parser().parse_args(["regrade", "--date", "2026-06-19"]))
    assert rc == 0
    assert written == {"date": "2026-06-19", "vid": "vidX", "verdict": "APPROVE"}
    assert draft["edition"]["rubric"]["verdict"] == "APPROVE"


# --- message subcommand -----------------------------------------------------
def test_message_parses_default_one_bot():
    # "both" is retired (fleet #206 item 5): the default is ONE bot.
    a = build_parser().parse_args(["message", "--text", "hello"])
    assert a.command == "message" and a.text == "hello" and a.which == "one"


def test_message_to_selects_bot():
    a = build_parser().parse_args(["message", "--text", "x", "--to", "openclaw"])
    assert a.which == "openclaw"


def test_message_requires_text():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["message", "--to", "both"])


def test_narrate_subcommand_parses_with_defaults():
    a = build_parser().parse_args(["narrate", "--date", "2026-06-06"])
    assert a.command == "narrate"
    assert a.prefix == "preview"
    assert a.publish is False
    assert a.live is False
    assert a.limit is None


def test_narrate_accepts_prefix_limit_publish_live():
    a = build_parser().parse_args(
        ["narrate", "--date", "2026-06-06", "--prefix", "content",
         "--limit", "3", "--publish", "--live"])
    assert a.prefix == "content" and a.limit == 3 and a.publish is True and a.live is True


def test_narrate_requires_date():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["narrate"])


def test_cmd_narrate_enriches_and_reports(monkeypatch, capsys):
    import json as _json

    from content_pipeline.agent import cli

    enriched = {
        "ai": {"headliner": {"title": "H", "audio_url": "u"}, "subarticles": [], "shorts": []},
        "fun": [], "podcast": {"audio_url": "p"}, "edition": {},
    }
    monkeypatch.setattr(
        cli, "_load_edition",
        lambda date, source, prefix="content", language=None: {
            "ai": {"headliner": {"title": "H"}, "subarticles": [], "shorts": []}, "fun": []})
    monkeypatch.setattr("content_pipeline.generate.narration.narrate_paper",
                        lambda paper, **kw: enriched)
    args = build_parser().parse_args(["narrate", "--date", "2026-06-06"])
    rc = cli.cmd_narrate(args)
    assert rc == 0
    report = _json.loads(capsys.readouterr().out)
    assert report["articles_narrated"] == 1
    assert report["podcast"] is True


def test_text_is_live(monkeypatch):
    from content_pipeline.agent import cli

    monkeypatch.setattr(cli, "_edition_paper", lambda date, prefix: {"generated_at": "t"})
    assert cli._text_is_live("2026-06-17") is True
    monkeypatch.setattr(cli, "_edition_paper", lambda date, prefix: None)
    assert cli._text_is_live("2026-06-17") is False


def test_cmd_narrate_publishes_live_only_when_text_live(monkeypatch, capsys):
    """Incremental audio: narrate --publish --live re-publishes a language LIVE only
    when the gate already promoted the text; a held edition stays in preview."""
    import json as _json

    from content_pipeline.agent import cli

    enriched = {"ai": {"headliner": {"title": "H", "audio_url": "u"}, "subarticles": [],
                       "shorts": []}, "fun": [], "podcast": None, "edition": {}}
    monkeypatch.setattr(cli, "_load_edition", lambda *a, **k: {
        "ai": {"headliner": {"title": "H"}, "subarticles": [], "shorts": []}, "fun": []})
    monkeypatch.setattr("content_pipeline.generate.narration.narrate_paper",
                        lambda paper, **kw: enriched)
    captured = {}
    monkeypatch.setattr(
        "content_pipeline.agent.publish.publish_paper",
        lambda paper, date, live=False, language=None: captured.update(live=live) or "key")

    monkeypatch.setattr(cli, "_text_is_live", lambda date: False)  # gate held → preview
    cli.cmd_narrate(build_parser().parse_args(
        ["narrate", "--date", "2026-06-17", "--publish", "--live"]))
    assert captured["live"] is False
    _json.loads(capsys.readouterr().out)  # drain

    monkeypatch.setattr(cli, "_text_is_live", lambda date: True)  # gate published → live
    cli.cmd_narrate(build_parser().parse_args(
        ["narrate", "--date", "2026-06-17", "--publish", "--live"]))
    assert captured["live"] is True


# --- content-aware already-live (versioning idempotency) --------------------
def _mini_paper(generated_at, *, narrated=False):
    """A minimal edition: 1 headliner + 1 fun item, optionally audio-enriched."""
    audio = "/tmp/audio/x.mp3" if narrated else None
    return {
        "generated_at": generated_at,
        "ai": {"headliner": {"title": "h", "audio_url": audio},
               "subarticles": [], "shorts": []},
        "fun": [{"title": "f", "audio_url": audio}],
        "podcast": {"audio_url": audio} if narrated else None,
        "podcast_tldr": None,
    }


def test_already_live_is_content_aware(monkeypatch):
    """The gate republishes when the draft differs from what's live (incl. a stale
    cross-date object), but is a no-op when the live edition IS the current draft."""
    from content_pipeline.agent import cli

    papers = {}
    monkeypatch.setattr(cli, "_edition_paper", lambda date, prefix: papers.get(prefix))
    # The local draft mirrors the preview (un-narrated) in these scenarios.
    monkeypatch.setattr(cli, "_load_draft", lambda date, language=None: papers["preview"])

    # Stale cross-content live (incident takedown) vs a newer draft → NOT live → republish.
    papers.update(content=_mini_paper("2026-06-03T21:46:00Z"),
                  preview=_mini_paper("2026-06-04T11:50:00Z"))
    assert cli._already_live("2026-06-04") is False

    # The current edition is already the latest → already-live → skip (no dup version).
    papers.update(content=_mini_paper("2026-06-04T11:50:00Z"),
                  preview=_mini_paper("2026-06-04T11:50:00Z"))
    assert cli._already_live("2026-06-04") is True

    # Nothing live yet → not live.
    papers.update(content=None, preview=_mini_paper("2026-06-04T11:50:00Z"))
    assert cli._already_live("2026-06-04") is False


def test_already_live_is_narration_aware(monkeypatch):
    """Narration enriches the LOCAL draft after generation; `generated_at` does not
    change. If the gate promoted the edition audio-less before narrate finished
    (the 2026-06-10 race), the next poll must see the narrated draft as NEW and
    republish — else the audio is stranded on disk forever."""
    from content_pipeline.agent import cli

    gen = "2026-06-10T05:00:02Z"
    papers = {"content": _mini_paper(gen), "preview": _mini_paper(gen)}
    local = {"paper": _mini_paper(gen, narrated=True)}
    monkeypatch.setattr(cli, "_edition_paper", lambda date, prefix: papers.get(prefix))
    monkeypatch.setattr(cli, "_load_draft", lambda date, language=None: local["paper"])

    # Same generated_at, but the local draft gained audio the live edition lacks
    # → NOT already-live → the gate re-promotes (audio reaches the site).
    assert cli._already_live("2026-06-10") is False

    # Once the narrated draft IS live, polls go back to no-op (no version churn).
    papers["content"] = _mini_paper(gen, narrated=True)
    assert cli._already_live("2026-06-10") is True

    # A draft that LOST narration (or a fresh un-narrated restage) must never
    # un-publish live audio — equal-or-less enrichment stays already-live.
    local["paper"] = _mini_paper(gen)
    assert cli._already_live("2026-06-10") is True


def test_already_live_survives_unreadable_local_draft(monkeypatch):
    """If the local draft can't be read (gate on another host, file gone), fall back
    to the plain generated_at comparison — never crash the poll."""
    from content_pipeline.agent import cli

    gen = "2026-06-10T05:00:02Z"
    monkeypatch.setattr(cli, "_edition_paper",
                        lambda date, prefix: _mini_paper(gen))

    def _boom(date, language=None):
        raise OSError("no draft anywhere")
    monkeypatch.setattr(cli, "_load_draft", _boom)
    assert cli._already_live("2026-06-10") is True


# --- multi-lingual CLI primitives -------------------------------------------
def test_narrate_parses_language():
    a = build_parser().parse_args(["narrate", "--date", "2026-06-08", "--language", "de"])
    assert a.language == "de"
    assert build_parser().parse_args(["narrate", "--date", "2026-06-08"]).language is None


def test_is_translation_only_for_non_source_languages():
    from content_pipeline.agent import cli
    assert cli._is_translation("de") is True
    assert cli._is_translation("en") is False     # the source language stays at the root prefix
    assert cli._is_translation(None) is False


def test_draft_path_is_language_suffixed_for_translations():
    from content_pipeline.agent import cli
    assert cli._draft_path("2026-06-08") == "/tmp/paper_content_2026-06-08.json"
    assert cli._draft_path("2026-06-08", "en") == "/tmp/paper_content_2026-06-08.json"   # source
    assert cli._draft_path("2026-06-08", "de") == "/tmp/paper_content_2026-06-08_de.json"


def test_load_edition_url_is_language_prefixed_for_translations(monkeypatch):
    import httpx

    from content_pipeline.agent import cli

    seen = {}

    class _Resp:
        def json(self):
            return {"ok": True}

    def _get(url, **kw):
        seen["url"] = url
        return _Resp()

    monkeypatch.setattr(httpx, "get", _get)
    cli._load_edition("2026-06-08", None, prefix="content", language="de")
    assert "/de/content/2026/06/08/paper_content.json" in seen["url"]
    cli._load_edition("2026-06-08", None, prefix="content", language="en")   # source → root
    assert seen["url"].endswith("/content/2026/06/08/paper_content.json")
    assert "/en/content/" not in seen["url"]


# ── the translation loop's language-leak step (advisory, never raises) ────────
def _translated_paper():
    from content_pipeline import compile as cc

    ai = {
        "headliner": {"title": "Kopf", "body": "b", "source_url": "https://x/h",
                      "image_url": "https://x/i"},
        "subarticles": [{"title": f"Sub{i}", "body": "b", "source_url": f"https://x/s{i}",
                         "image_url": "https://x/i"} for i in range(2)],
        "shorts": [{"title": f"Kurz{i}", "body": "b", "source_url": f"https://x/k{i}"}
                   for i in range(8)],
    }
    fun = [{"title": f"Spass{i}", "body": "b", "source_url": f"https://x/f{i}",
            "image_url": "https://x/i", "source": "Creator"} for i in range(4)]
    return cc.build_paper("2026-12-05", "t", ai=ai, fun=fun)


def test_translation_leak_is_stamped_and_joins_the_degraded_note():
    from content_pipeline.agent import cli

    paper = _translated_paper()
    paper["ai"]["shorts"][2]["body"] = "Die Warmwasser制备 ist teuer."
    degraded = {"de": "sections kept English: fun"}
    cli._flag_translation_leaks(paper, "de", degraded)
    assert paper["ai"]["shorts"][2]["_qc"]["flag"] == "language_leak"
    assert degraded == {
        "de": "sections kept English: fun; stray Chinese text in ai.shorts.2 (“Warmwasser制备”)"}
    assert len(paper["ai"]["shorts"]) == 8                 # nothing dropped


def test_clean_translation_adds_no_degraded_note():
    from content_pipeline.agent import cli

    paper, degraded = _translated_paper(), {}
    cli._flag_translation_leaks(paper, "fr", degraded)
    assert degraded == {}
    cli._flag_translation_leaks(paper, "ja", degraded)     # never checked
    assert degraded == {}


def test_a_crash_in_the_leak_check_never_costs_a_language_its_edition(monkeypatch):
    # cmd_run calls this inside the per-language try, where an exception would mark the
    # language failed and skip its publish. It must swallow its own failure.
    from content_pipeline.agent import article_review, cli

    def _boom(paper, language=None):
        raise RuntimeError("leak check exploded")

    monkeypatch.setattr(article_review, "stamp_language_leaks", _boom)
    paper, degraded = _translated_paper(), {}
    cli._flag_translation_leaks(paper, "de", degraded)     # must not raise
    assert degraded == {}                                  # and the language is not marked


def _run_with_translations(monkeypatch, tmp_path, *, leak_in=(), crash=False):
    """Drive the real ``cmd_run`` translation loop with every side effect stubbed.
    Returns ``(published, notified)``: the papers handed to publish per language, and
    the ``_notify_safe`` calls."""
    import argparse
    import copy

    from content_pipeline.agent import article_review, cli, editor_in_chief, publish, review
    from content_pipeline.generate import translate

    english = _translated_paper()
    published, notified = {}, []

    def _translate(paper, lang):
        out = copy.deepcopy(paper)
        out["edition"]["language"] = lang
        if lang in leak_in:
            out["ai"]["shorts"][2]["body"] = "Die Warmwasser制备 ist teuer."
        return out

    def _publish(paper, date_iso, *, live=False, language=None):
        published[language or "en"] = paper
        return f"{language or 'en'}/preview"

    monkeypatch.setattr(editor_in_chief, "run_edition", lambda *a, **k: english)
    monkeypatch.setattr(publish, "publish_paper", _publish)
    monkeypatch.setattr(translate, "translate_paper", _translate)
    monkeypatch.setattr(translate, "translation_coverage",
                        lambda src, out: {"ratio": 1.0, "translated": 1, "total": 1})
    monkeypatch.setattr(review, "validate_paper", lambda paper, **k: {"valid": True})
    monkeypatch.setattr(cli, "_announce_safe", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_write_rubric_verdict_safe", lambda *a, **k: None)
    monkeypatch.setattr(cli, "_notify_safe", lambda event, date, **kw: notified.append((event, kw)))
    monkeypatch.setattr(cli, "_draft_path",
                        lambda date, lang=None: str(tmp_path / f"draft_{lang or 'en'}.json"))
    monkeypatch.setattr(cli.content_cfg, "languages", ["en", "de", "fr"])
    if crash:
        def _boom(paper, language=None):
            raise RuntimeError("leak check exploded")
        monkeypatch.setattr(article_review, "stamp_language_leaks", _boom)

    args = argparse.Namespace(date="2026-12-05", publish_draft=True, no_recency=False,
                              out=str(tmp_path / "en.json"))
    assert cli.cmd_run(args) == 0
    return published, notified


def test_cmd_run_publishes_a_leaking_translation_stamped_and_reports_it(monkeypatch, tmp_path):
    published, notified = _run_with_translations(monkeypatch, tmp_path, leak_in=("de",))
    assert sorted(published) == ["de", "en", "fr"]          # the leaking language PUBLISHED
    assert published["de"]["ai"]["shorts"][2]["_qc"]["flag"] == "language_leak"
    assert len(published["de"]["ai"]["shorts"]) == 8         # nothing dropped
    assert "_qc" not in published["fr"]["ai"]["shorts"][2]
    degraded = [kw["degraded"] for event, kw in notified if event == "translation_degraded"]
    assert degraded == [{"de": "stray Chinese text in ai.shorts.2 (“Warmwasser制备”)"}]
    staged = json.loads((tmp_path / "draft_de.json").read_text(encoding="utf-8"))
    assert staged["ai"]["shorts"][2]["_qc"]["flag"] == "language_leak"   # the gate promotes this


def test_cmd_run_still_publishes_every_language_when_the_leak_check_crashes(monkeypatch, tmp_path):
    published, notified = _run_with_translations(monkeypatch, tmp_path, leak_in=("de",), crash=True)
    assert sorted(published) == ["de", "en", "fr"]
    assert [e for e, _ in notified if e == "translation_degraded"] == []


# ── the OTHER path that translates and publishes: a human remove-and-publish ──
def _retranslate_and_promote(monkeypatch, *, crash=False):
    """Drive the real ``_publish_translations_live`` re-translate branch: the cleaned
    English edition is translated again and promoted LIVE, outside ``cmd_run``'s loop.
    Returns ``(result, published, notified)``."""
    import copy

    from content_pipeline.agent import article_review, cli
    from content_pipeline.generate import translate

    published, notified = {}, []

    def _translate(paper, lang):
        out = copy.deepcopy(paper)
        out["edition"]["language"] = lang
        if lang == "de":
            out["ai"]["shorts"][2]["body"] = "Die Warmwasser制备 ist teuer."
        return out

    def _publish_live(date_iso, paper, *, note=None, language=None):
        published[language] = paper
        return 0

    monkeypatch.setattr(translate, "translate_paper", _translate)
    monkeypatch.setattr(cli, "_publish_paper_live", _publish_live)
    monkeypatch.setattr(cli, "_notify_safe", lambda event, date, **kw: notified.append((event, kw)))
    monkeypatch.setattr(cli.content_cfg, "languages", ["en", "de", "fr"])
    if crash:
        def _boom(paper, language=None):
            raise RuntimeError("leak check exploded")
        monkeypatch.setattr(article_review, "stamp_language_leaks", _boom)

    result = cli._publish_translations_live("2026-12-05", retranslate_from=_translated_paper())
    return result, published, notified


def test_a_remediated_edition_is_re_translated_through_the_leak_check(monkeypatch):
    # No judge reads a translation, and this one never passes cmd_run's loop: it is
    # translated on Qwen4 and goes straight to the live tree.
    result, published, notified = _retranslate_and_promote(monkeypatch)
    assert result == {"de": "published", "fr": "published"}   # the leaking language PUBLISHED
    assert published["de"]["ai"]["shorts"][2]["_qc"]["flag"] == "language_leak"
    assert len(published["de"]["ai"]["shorts"]) == 8           # nothing dropped
    assert "_qc" not in published["fr"]["ai"]["shorts"][2]
    degraded = [kw["degraded"] for event, kw in notified if event == "translation_degraded"]
    assert degraded == [{"de": "stray Chinese text in ai.shorts.2 (“Warmwasser制备”)"}]


def test_a_crash_in_the_leak_check_never_costs_a_remediated_language(monkeypatch):
    result, published, notified = _retranslate_and_promote(monkeypatch, crash=True)
    assert result == {"de": "published", "fr": "published"}
    assert sorted(published) == ["de", "fr"]
    assert notified == []


def test_promoting_the_staged_drafts_does_not_check_or_report_them_again(monkeypatch):
    # The ordinary gate promotes each language's draft as cmd_run staged it: already
    # stamped, already reported. A second translation_degraded event would be a repeat.
    from content_pipeline.agent import cli

    staged = _translated_paper()
    staged["ai"]["shorts"][2]["body"] = "Die Warmwasser制备 ist teuer."
    published, notified = {}, []
    monkeypatch.setattr(cli, "_load_draft", lambda date, lang=None: staged)
    monkeypatch.setattr(cli, "_publish_paper_live",
                        lambda date, paper, *, note=None, language=None:
                        published.update({language: paper}) or 0)
    monkeypatch.setattr(cli, "_notify_safe", lambda event, date, **kw: notified.append((event, kw)))
    monkeypatch.setattr(cli.content_cfg, "languages", ["en", "de"])
    assert cli._publish_translations_live("2026-12-05") == {"de": "published"}
    assert published["de"] is staged and notified == []
