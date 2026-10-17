"""Phase 7B: contextual references — ordinals against the LAST result set,
user corrections, result noting, and file-search recency ranking."""
import json
from pathlib import Path
from types import SimpleNamespace

from core.context import (
    MAX_RESULTS, TaskContext, authorize_dispatch, resolve_tool_args, task_ctx,
)
from actions.file_controller import rank_matches


# ── noting results ───────────────────────────────────────────────────────────

def test_note_results_replaces_previous_set():
    tc = TaskContext()
    tc.note_results("file", ["a.txt", "b.txt", "c.txt"])
    tc.note_results("tab", ["Docs", "Mail"])
    assert tc.summary()["last_results"] == ["Docs", "Mail"]   # latest wins


def test_note_results_caps_and_extracts_labels():
    tc = TaskContext()
    tc.note_results("file", [f"f{i}.txt" for i in range(20)])
    assert len(tc.summary()["last_results"]) == MAX_RESULTS
    tc.note_results("file", [{"title": "Page A"}, {"path": "/tmp/x"}, "", None])
    assert tc.summary()["last_results"] == ["Page A", "/tmp/x"]


# ── ordinal resolution ───────────────────────────────────────────────────────

def test_ordinals_resolve_against_last_results_in_order():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_results("file", ["alpha.txt", "beta.txt", "gamma.txt"])
    assert tc.resolve("the second result")["id"] == "beta.txt"
    assert tc.resolve("first result")["id"] == "alpha.txt"
    assert tc.resolve("third result")["id"] == "gamma.txt"
    assert tc.resolve("last result")["id"] == "gamma.txt"


def test_ordinal_labels_are_positional_and_unverified():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_results("file", ["alpha.txt", "beta.txt"])
    rec = tc.resolve("the second result")
    assert rec["label"] == "result 2: beta.txt"
    assert rec["verified"] is False


def test_ordinal_out_of_range_or_absent_returns_none():
    tc = TaskContext()
    tc.note_results("file", ["a.txt", "b.txt"])
    assert tc.resolve("the fifth result") is None
    assert tc.resolve("the first tab") is None       # kind mismatch → no guess
    fresh = TaskContext()
    assert fresh.resolve("the second result") is None  # no results at all


def test_plain_references_use_current_and_previous_resources():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "one.txt", "one.txt")
    tc.note_resource("file", "two.txt", "two.txt")
    assert tc.resolve("it")["label"] == "two.txt"
    assert tc.resolve("the file")["label"] == "two.txt"
    assert tc.resolve("the previous one")["label"] == "one.txt"


# ── corrections ──────────────────────────────────────────────────────────────

def test_correction_replaces_the_current_resource():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "screenshot.png", "screenshot.png")
    rec = tc.correct_resource("report.pdf", kind="file")
    assert rec["label"] == "report.pdf"
    assert rec["corrected"] is True
    cur = tc.current_resource()
    assert cur["label"] == "report.pdf"
    assert "screenshot.png" not in [r["label"] for r in tc.recent_resources()]
    assert tc.summary()["corrections"] == 1


def test_correction_with_empty_label_does_not_count():
    tc = TaskContext()
    tc.note_resource("file", "keep.txt", "keep.txt")
    tc.correct_resource("   ")
    assert tc.summary()["corrections"] == 0


def test_correction_is_visible_in_the_prompt_block():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "wrong.png", "wrong.png")
    tc.correct_resource("right.pdf", kind="file")
    block = tc.prompt_block()
    assert "context_note (correct=...)" in block
    assert "Current resource: file right.pdf" in block


def test_summary_stays_json_safe_with_results():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_results("file", ["a", "b"])
    tc.note_resource("file", "a", "a")
    json.dumps(tc.summary())


# ── file ranking: tier first, recency within tier ────────────────────────────

class _F:
    """Minimal file stand-in with a controllable mtime."""
    def __init__(self, name, mtime):
        self.name = name
        self._mtime = mtime

    def stat(self):
        return SimpleNamespace(st_mtime=self._mtime)


def test_rank_matches_prefers_prefix_over_substring_over_extension_only():
    items = [_F("notes.md", 1), _F("my_report_draft.docx", 1),
             _F("report_final.pdf", 1), _F("report.txt", 1)]
    ranked = [f.name for f in rank_matches("report", items)]
    assert ranked == ["report_final.pdf", "report.txt",   # prefix tier
                      "my_report_draft.docx",              # substring tier
                      "notes.md"]                          # no match at all


def test_rank_matches_exact_filename_beats_a_newer_prefix_match():
    items = [_F("report.txt", 999.0), _F("report", 1.0)]
    assert [f.name for f in rank_matches("report", items)] == ["report", "report.txt"]


def test_rank_matches_recency_breaks_ties_within_a_tier():
    items = [_F("report_old.pdf", 100.0), _F("report_new.pdf", 900.0),
             _F("report_mid.pdf", 500.0)]
    ranked = [f.name for f in rank_matches("report", items)]
    assert ranked == ["report_new.pdf", "report_mid.pdf", "report_old.pdf"]


def test_rank_matches_without_name_is_pure_recency():
    items = [_F("old.txt", 100.0), _F("new.txt", 900.0)]
    ranked = [f.name for f in rank_matches("", items)]
    assert ranked == ["new.txt", "old.txt"]


def test_rank_matches_missing_stat_falls_back_to_stable_order():
    class NoStat:
        def __init__(self, name):
            self.name = name

    items = [NoStat("b.txt"), NoStat("a.txt")]
    ranked = [f.name for f in rank_matches("", items)]
    assert ranked == ["b.txt", "a.txt"]       # equal keys keep input order


# ── find_files notes its results for ordinal follow-ups ──────────────────────

def test_find_files_notes_results_for_ordinals(tmp_path):
    (tmp_path / "alpha.txt").write_text("a")
    (tmp_path / "beta.txt").write_text("b")
    tc = task_ctx()
    old = tc.summary()["last_results"]
    try:
        from actions.file_controller import find_files
        out = find_files(name="txt", path=str(tmp_path))
        assert "alpha.txt" in out and "beta.txt" in out
        assert set(tc.summary()["last_results"]) == {"alpha.txt", "beta.txt"}
        assert tc.resolve("the first result")["id"] in ("alpha.txt", "beta.txt")
    finally:
        tc.note_results("file", old)               # leave the singleton clean


# ── tool-arg reference gate: resolve → confidence check → dispatch ───────────

def test_resolve_tool_args_rewrites_reference_to_current_resource():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "/dl/report.xlsx", "report.xlsx", verified=True)
    args, ref, resolved = resolve_tool_args({"name": "that file"}, ctx=tc)
    assert ref == "that file"
    assert resolved == "/dl/report.xlsx"
    assert args["name"] == "/dl/report.xlsx"


def test_resolve_tool_args_leaves_concrete_targets_alone():
    tc = TaskContext()
    tc.note_resource("file", "/dl/report.xlsx", "report.xlsx")
    out, ref, resolved = resolve_tool_args(
        {"name": "report.xlsx", "path": "C:/dl"}, ctx=tc)
    assert (ref, resolved) == ("", "")
    assert out == {"name": "report.xlsx", "path": "C:/dl"}


def test_resolve_tool_args_flags_ambiguity_when_nothing_matches():
    empty = TaskContext()                            # nothing recent to point at
    out, ref, resolved = resolve_tool_args({"name": "that file"}, ctx=empty)
    assert ref == "that file" and resolved == ""
    assert out["name"] == "that file"                # raw phrase never dispatched


def test_resolve_tool_args_kind_mismatch_is_ambiguous():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("application", "chrome", "chrome")
    out, ref, resolved = resolve_tool_args({"target": "that file"}, ctx=tc)
    assert ref == "that file" and resolved == ""     # no file resource → ask


def test_resolve_tool_args_ordinal_uses_last_result_set():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_results("file", ["report.xlsx", "main.py", "architecture.pdf"])
    args, ref, resolved = resolve_tool_args({"path": "the second result"}, ctx=tc)
    assert ref and resolved == "main.py"


def test_resolve_tool_args_previous_marker_walks_back():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("tab", "https://a.example", "Docs")
    tc.note_resource("tab", "https://b.example", "Mail")
    args, ref, resolved = resolve_tool_args({"url": "the previous tab"}, ctx=tc)
    assert ref and resolved == "https://a.example"


def test_resolve_tool_args_bare_kind_phrase_resolves():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("application", "spotify", "spotify")
    tc.note_resource("file", "/dl/report.xlsx", "report.xlsx")
    args, ref, resolved = resolve_tool_args({"app_name": "the app"}, ctx=tc)
    assert ref and resolved == "spotify"


def test_resolve_tool_args_never_touches_content_args():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "/dl/report.xlsx", "report.xlsx")
    args = {"text": "tell it to stop", "query": "that time"}
    out, ref, resolved = resolve_tool_args(args, ctx=tc)
    assert (ref, resolved) == ("", "")
    assert out == args


# ── Phase 7A.1: precedence — prior marker, short history, repeated notes ─────

def test_previous_marker_prior_is_word_boundary_safe():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "/dl/a.txt", "a.txt")
    tc.note_resource("file", "/dl/b.txt", "b.txt")
    assert tc.resolve("the prior file")["id"] == "/dl/a.txt"
    tc.note_resource("file", "/dl/priority.txt", "priority.txt")
    # "prior" inside another word is not a previous marker
    assert tc.resolve("the priority file")["id"] == "/dl/priority.txt"


def test_previous_with_short_history_is_none_never_current():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "/dl/only.txt", "only.txt")
    assert tc.resolve("the previous file") is None     # never the current one
    assert TaskContext().resolve("the previous file") is None


def test_renoting_a_resource_refreshes_recency():
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "/dl/a.txt", "a.txt")
    tc.note_resource("file", "/dl/b.txt", "b.txt")
    tc.note_resource("file", "/dl/a.txt", "a.txt")     # touched again
    assert tc.resolve("it")["id"] == "/dl/a.txt"
    assert tc.resolve("the previous file")["id"] == "/dl/b.txt"


# ── Phase 7A.1: utterance-keyed dispatch authorization ───────────────────────

def _fc_ctx(tmp_path, *names):
    tc = TaskContext(clock=lambda: 100.0)
    for n in names:
        (tmp_path / n).write_text("x")
        tc.note_resource("file", str(tmp_path / n), n, verified=True)
    tc.note_folder(str(tmp_path))
    return tc


def test_authorize_destructive_ambiguous_is_refused_even_with_concrete_args(tmp_path):
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_results("file", ["sales.xlsx", "costs.xlsx"])   # no current resource
    args, refusal = authorize_dispatch(
        "file_controller", {"action": "delete", "name": "costs.xlsx"},
        "Delete that file.", ctx=tc)
    assert refusal and refusal["status"] == "ambiguous_reference"
    assert args["name"] == "costs.xlsx"   # the model's pick never bypasses


def test_authorize_destructive_unique_rewrites_to_the_request_target(tmp_path):
    tc = _fc_ctx(tmp_path, "report.xlsx", "budget.xlsx")
    args, refusal = authorize_dispatch(
        "file_controller", {"action": "delete", "name": "budget.xlsx"},
        "Delete the previous file.", ctx=tc)
    assert refusal is None
    assert Path(args["path"]) == tmp_path / "report.xlsx"
    assert args["name"] == ""             # canonical: path=<file>, no name


def test_authorize_destructive_ordinal_reaches_the_right_result(tmp_path):
    tc = TaskContext(clock=lambda: 100.0)
    for n in ("a.txt", "b.txt"):
        (tmp_path / n).write_text("x")
    tc.note_folder(str(tmp_path))
    tc.note_results("file", ["a.txt", "b.txt"])
    args, refusal = authorize_dispatch(
        "file_controller", {"action": "delete", "name": "a.txt"},
        "Delete the second one.", ctx=tc)
    assert refusal is None
    assert Path(args["path"]) == tmp_path / "b.txt"


def test_authorize_explicit_literal_wins_over_context(tmp_path):
    tc = _fc_ctx(tmp_path, "costs.xlsx", "sales.xlsx")
    args = {"action": "delete", "name": "costs.xlsx"}
    out, refusal = authorize_dispatch(
        "file_controller", args, "Delete costs.xlsx.", ctx=tc)
    assert refusal is None and out == args


def test_authorize_non_destructive_ambiguous_passes_through():
    tc = TaskContext()                             # nothing resolves
    args = {"action": "read", "path": "report.xlsx"}
    out, refusal = authorize_dispatch(
        "file_controller", args, "Open that file.", ctx=tc)
    assert refusal is None and out == args


def test_authorize_open_app_previous_rewrites(tmp_path):
    tc = _fc_ctx(tmp_path, "report.xlsx", "budget.xlsx")
    args, refusal = authorize_dispatch(
        "open_app", {"app_name": str(tmp_path / "budget.xlsx")},
        "Open the previous file.", ctx=tc)
    assert refusal is None
    assert Path(args["app_name"]) == tmp_path / "report.xlsx"


def test_authorize_out_of_scope_tools_and_content_never_touched():
    args = {"query": "that file"}
    out, refusal = authorize_dispatch("recall_memory", args, "Delete that file.")
    assert (out, refusal) == (args, None)
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_resource("file", "/dl/report.xlsx", "report.xlsx")
    # find's name is a search fragment — a query, never a rewrite target
    args = {"action": "find", "name": "that file"}
    out, refusal = authorize_dispatch("file_controller", args, "Find that file.", ctx=tc)
    assert (out, refusal) == (args, None)


def test_authorize_destructive_missing_target_is_refused_not_guessed(tmp_path):
    tc = TaskContext(clock=lambda: 100.0)
    tc.note_folder(str(tmp_path))
    (tmp_path / "real.xlsx").write_text("x")
    tc.note_resource("file", str(tmp_path / "ghost.xlsx"), "ghost.xlsx")
    args, refusal = authorize_dispatch(
        "file_controller", {"action": "delete", "name": "real.xlsx"},
        "Delete that file.", ctx=tc)
    assert refusal and refusal["status"] == "ambiguous_reference"


# ── Phase 7A.1: canonical target contract ────────────────────────────────────

def test_file_controller_rejects_conflicting_path_and_name(tmp_path):
    from actions.file_controller import file_controller
    f = tmp_path / "sales.xlsx"
    f.write_text("x")
    out = json.loads(file_controller(parameters={
        "action": "read", "path": str(f), "name": "sales.xlsx"}))
    assert out["status"] == "invalid_args"
    assert "conflicting" in out["error"]


def test_file_controller_canonical_folder_plus_name_works(tmp_path):
    from actions.file_controller import file_controller
    (tmp_path / "a.txt").write_text("hello")
    out = file_controller(parameters={
        "action": "read", "path": str(tmp_path), "name": "a.txt"})
    assert out == "hello"


def test_file_controller_path_alone_is_canonical(tmp_path):
    from actions.file_controller import file_controller
    f = tmp_path / "b.txt"
    f.write_text("body")
    assert file_controller(parameters={"action": "read", "path": str(f)}) == "body"


def test_restore_from_trash_never_claims_without_the_file(tmp_path):
    from actions.file_controller import _restore_from_trash
    msg = _restore_from_trash(tmp_path / "ghost.xlsx")
    assert "restored from" not in msg.lower()      # the success claim
    assert "Recycle Bin" in msg
