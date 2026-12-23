"""An Export is named from its Source and never overwrites an earlier one."""

from pathlib import Path

import pytest

from readily_engine.narration.export import (
    default_audio_folder,
    file_stem,
    publish_export,
)


def test_exports_go_where_the_shell_says(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The shell resolves the platform's Documents folder and names this one
    # for its "Open audio folder" button too (`src-tauri/src/data.rs`).
    monkeypatch.setenv("READILY_AUDIO_DIR", str(tmp_path / "Readily"))

    assert default_audio_folder() == tmp_path / "Readily"


def test_a_standalone_engine_exports_to_readily_in_documents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("READILY_AUDIO_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))

    assert default_audio_folder() == tmp_path / "Documents" / "Readily"


def test_exporting_the_same_source_again_never_overwrites_the_first(
    tmp_path: Path,
) -> None:
    # The reader's earlier files are theirs to keep.
    out = tmp_path / "out"
    out.mkdir()
    (out / "Hello 2.wav").write_bytes(b"kept")
    made = []
    for n in range(2):
        staged = tmp_path / f"staged{n}.wav"
        staged.write_bytes(f"export {n}".encode())
        made.append(publish_export(staged, out, "Hello", "wav"))

    assert [path.name for path in made] == ["Hello.wav", "Hello 3.wav"]
    assert (out / "Hello 2.wav").read_bytes() == b"kept"


@pytest.mark.parametrize(
    ("source", "stem"),
    [
        ("  The sea\n was calm.  ", "The sea was calm"),
        ("notes/2026: draft\\final", "notes 2026 draft final"),
        ("   ", "Narration"),
        ("...hidden", "hidden"),
        ("tab\tand\u0007bell", "tab and bell"),
        (f"{'x' * 46}. and more", "x" * 46),
    ],
)
def test_an_export_is_named_from_its_sources_first_words(
    source: str, stem: str
) -> None:
    assert file_stem(source) == stem


def test_a_long_source_is_cut_to_a_name_the_finder_can_show() -> None:
    assert len(file_stem("x" * 80)) == 48
    # Code points, not bytes or UTF-16 units: an emoji is never split.
    assert file_stem(f"{'x' * 47}🦉 and more") == f"{'x' * 47}🦉"
