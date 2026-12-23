"""What each licence on the Catalog's allowlist is, in two tables (ADR 0009).

Facts about a licence, never about an entry. A dependency leaf: the manifest
schema validates entries against `LICENCE_OBLIGATIONS` (§2's table: the
allowlist, and what a licence obliges Readily to carry with the weights).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from types import MappingProxyType

# The names upstreams give their licence file, since Hugging Face paths are
# case-sensitive and a casefolded stem is how a pinned file is recognised.
_LICENCE_NAMES = frozenset(f"license{suffix}" for suffix in ("", ".md", ".txt"))


def is_licence_file(path: str) -> bool:
    """Whether a manifest path is a licence text by name, in any directory.

    A NOTICE is not one: it names other people's licences by design. Nor is
    a weights file that happens to start with the word.
    """
    return PurePosixPath(path).name.casefold() in _LICENCE_NAMES


def is_notice_file(path: str) -> bool:
    """Whether a manifest path is the `Notice` a licence prescribes by name
    (Llama §1.b.iii spells it so), in any directory.

    Only the bare stem: `NOTICE.md` or `NOTICE.txt` is a third-party notice
    of upstream's own, pinned like any other file and never stood in for it.
    """
    return PurePosixPath(path).name.casefold() == "notice"


@dataclass(frozen=True, slots=True)
class ReaderAttributionObligations:
    warranty_notice: str


@dataclass(frozen=True, slots=True)
class LicenceObligations:
    """What one allowlisted licence obliges Readily to do when it hands the
    weights to a reader (ADR 0009 §2's table, one row).

    Text fields rather than flags because other code writes the strings
    out: the store writes `notice` into a `Notice` file next to the
    weights, and the sheet prints `display_name`, `credit`, and the reader
    attribution fields. The `binds_reader` field turns on the "downloading
    accepts" clause. A fact about the licence, never about the entry, so
    an entry cannot fill it in.
    """

    display_name: str
    # The exact text the licence prescribes for a `Notice` file shipped with
    # the weights (Llama §1.b.iii), or None when it prescribes
    # none. The licence's own words, not a paraphrase.
    notice: str | None
    # The line the licence asks the product to display (Llama §1.b.i(B)).
    credit: str | None
    reader_attribution: ReaderAttributionObligations | None
    # Whether the licence reaches the reader and not only Readily: a use
    # policy the reader inherits by running the model. Accepted by
    # downloading, and the sheet says so (ADR 0009 §4).
    binds_reader: bool
    # Whether what Readily must ship is the licensor's own copyright notice
    # (ADR 0009 §2: MIT and BSD, "the notice"). The entry pins upstream's
    # licence file when one exists. Otherwise it declares the holder line in
    # `copyright_notice` and the store writes that line above the bundled
    # terms (ADR 0009's 2026-09-03 amendment).
    requires_holder_notice: bool

    @property
    def requires_attribution(self) -> bool:
        return self.reader_attribution is not None


def _llama(version: str) -> LicenceObligations:
    return LicenceObligations(
        display_name=f"Llama {version} Community License",
        notice=(
            f"Llama {version} is licensed under the Llama {version} Community "
            "License, Copyright © Meta Platforms, Inc. All Rights Reserved."
        ),
        credit="Built with Llama",
        reader_attribution=None,
        binds_reader=True,
        requires_holder_notice=False,
    )


def _no_obligations_on_the_reader(
    display_name: str,
    *,
    requires_holder_notice: bool = False,
    reader_attribution: ReaderAttributionObligations | None = None,
) -> LicenceObligations:
    return LicenceObligations(
        display_name=display_name,
        notice=None,
        credit=None,
        reader_attribution=reader_attribution,
        binds_reader=False,
        requires_holder_notice=requires_holder_notice,
    )


def _openrail_m(display_name: str) -> LicenceObligations:
    return LicenceObligations(
        display_name=display_name,
        notice=None,
        credit=None,
        reader_attribution=None,
        binds_reader=True,
        requires_holder_notice=False,
    )


def _the_notice(display_name: str) -> LicenceObligations:
    return _no_obligations_on_the_reader(display_name, requires_holder_notice=True)


# The licences a Voice Model may ship under: every licence that lets Readily
# redistribute the weights to an end user for ordinary personal use, and what
# each obliges Readily to carry with them (ADR 0009 §2). Model weights are
# not linked into a shipped process, so they miss every dependency gate, and
# the bar here is not the dependency policy's "permissive": a licence that
# binds the reader (Llama, OpenRAIL-M) is admitted, and the app
# discharges its obligations, while a scope narrower than personal use
# (non-commercial, research-only) and copyleft weights stay out. Keys are
# SPDX ids where SPDX has one and Hugging Face's `license` tag where it does
# not, because the model card is where a Catalog reviewer reads them. Enforced on the
# manifest schema, so the Engine refuses to start on an entry off the list.
# The list moves only by an ADR amending 0009, never by a widened literal here.
LICENCE_OBLIGATIONS: Mapping[str, LicenceObligations] = MappingProxyType(
    {
        "MIT": _the_notice("MIT"),
        "BSD-2-Clause": _the_notice("BSD 2-Clause"),
        "BSD-3-Clause": _the_notice("BSD 3-Clause"),
        "CC0-1.0": _no_obligations_on_the_reader("CC0 1.0"),
        "Apache-2.0": _no_obligations_on_the_reader("Apache 2.0"),
        "CC-BY-4.0": _no_obligations_on_the_reader(
            "Creative Commons Attribution 4.0",
            reader_attribution=ReaderAttributionObligations(
                warranty_notice=(
                    "Section 5 \N{EN DASH} Disclaimer of Warranties and "
                    "Limitation of Liability."
                )
            ),
        ),
        "llama3.1": _llama("3.1"),
        "llama3.2": _llama("3.2"),
        "llama3.3": _llama("3.3"),
        "llama4": _llama("4"),
        "bigscience-openrail-m": _openrail_m("BigScience OpenRAIL-M"),
        "creativeml-openrail-m": _openrail_m("CreativeML OpenRAIL-M"),
    }
)
