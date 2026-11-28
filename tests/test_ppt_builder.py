"""PowerPoint builder: a deck with no subtitle must still be created."""
import pytest

pytest.importorskip("pptx")


def test_deck_without_subtitle_is_created(tmp_path):
    from actions.ppt_builder import execute
    out = tmp_path / "deck.pptx"
    msg = execute({
        "title": "OPERO test",
        "slides": [{"title": "One", "bullets": ["a", "b"]}],
        "output_path": str(out),
        "open_after": False,
    })
    assert "Presentation created" in msg, msg
    assert out.is_file()
