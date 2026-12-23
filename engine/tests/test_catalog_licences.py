"""The licence travels with the weights (ADR 0009 §3): the app bundles every
allowlisted licence's text and knows which files the store writes next to a
download.
"""

import pytest
from conftest import FILES, make_entry

from readily_engine.catalog import LICENCE_OBLIGATIONS, MANIFEST_PATH
from readily_engine.catalog.licence_table import is_licence_file
from readily_engine.catalog.licences import (
    LICENSES_DIR,
    files_the_store_writes,
    licence_text,
)


def test_the_bundled_texts_live_beside_the_manifest():
    assert MANIFEST_PATH.parent / "licenses" == LICENSES_DIR


def test_every_allowlisted_licence_has_its_text_bundled_and_nothing_else_is():
    bundled = {path.stem for path in LICENSES_DIR.glob("*.txt")}

    assert bundled == set(LICENCE_OBLIGATIONS)
    assert all(licence_text(licence).strip() for licence in LICENCE_OBLIGATIONS)


@pytest.mark.parametrize("licence", sorted(LICENCE_OBLIGATIONS))
def test_no_bundled_text_hands_a_reader_a_placeholder(licence: str):
    # Apache's appendix is a template by design; nothing before its terms
    # end is one, no other text has a blank for a name or a year, and none
    # asserts some particular licensor's copyright over whatever it is
    # written beside.
    text = licence_text(licence).split("END OF TERMS AND CONDITIONS")[0]
    assert "<" not in text
    assert "[yyyy]" not in text
    assert "copyright (c)" not in text.casefold()


def test_a_licence_file_is_known_by_its_name_wherever_it_sits():
    assert is_licence_file("LICENSE")
    assert is_licence_file("license.txt")
    assert is_licence_file("onnx/LICENSE.md")
    assert not is_licence_file("NOTICE")
    assert not is_licence_file("license_head.bin")


class TestFilesTheStoreWrites:
    def test_an_entry_without_upstream_s_licence_file_gets_the_bundled_copy(self):
        written = files_the_store_writes(make_entry(FILES, license="Apache-2.0"))

        assert written == {"LICENSE": licence_text("Apache-2.0")}

    @pytest.mark.parametrize("licence", ["MIT", "BSD-2-Clause", "BSD-3-Clause"])
    def test_a_notice_without_upstream_s_file_gets_its_holder_line_written(
        self, licence: str
    ):
        notice = "Copyright (c) 2024 Acme"
        entry = make_entry(
            FILES,
            license=licence,
            copyright_notice=notice,
        )

        written = files_the_store_writes(entry)["LICENSE"]

        assert written.startswith(
            f"{LICENCE_OBLIGATIONS[licence].display_name} License\n\n{notice}\n\n"
        )
        assert licence_text(licence) in written

    def test_upstream_s_own_licence_file_is_not_shadowed(self):
        entry = make_entry(
            {**FILES, "LICENSE.txt": b"MIT..."}, license="MIT", copyright_notice="Acme"
        )

        assert files_the_store_writes(entry) == {}

    def test_a_licence_with_a_prescribed_notice_gets_it_written(self):
        entry = make_entry(FILES, license="llama3.1")

        written = files_the_store_writes(entry)

        assert written["Notice"] == LICENCE_OBLIGATIONS["llama3.1"].notice
        assert written["LICENSE"] == licence_text("llama3.1")

    def test_a_licence_with_no_prescribed_notice_gets_none(self):
        written = files_the_store_writes(make_entry(FILES, license="CC0-1.0"))

        assert "Notice" not in written

    def test_upstream_s_own_notice_file_is_the_one_that_ships(self):
        # Llama §1.b.iii asks every distributor for the same `Notice`, so a
        # compliant upstream ships it already; pinned, it is the hash-verified
        # copy and the store's own would only overwrite it.
        notice = LICENCE_OBLIGATIONS["llama3.1"].notice
        assert notice is not None
        prescribed = notice.encode()
        entry = make_entry({**FILES, "NOTICE": prescribed}, license="llama3.1")

        assert "Notice" not in files_the_store_writes(entry)

    def test_a_notice_under_another_name_does_not_stand_in_for_the_prescribed_one(
        self,
    ):
        entry = make_entry({**FILES, "NOTICE.md": b"Vendored: ..."}, license="llama3.1")

        prescribed = LICENCE_OBLIGATIONS["llama3.1"].notice
        assert files_the_store_writes(entry)["Notice"] == prescribed
