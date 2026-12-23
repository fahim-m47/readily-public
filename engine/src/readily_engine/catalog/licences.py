"""The licence travels with the weights (ADR 0009 §3).

Facts about a licence, not about an entry: the canonical text the app bundles
for every id on the allowlist, and which files the store writes into a
promoted directory from the app's own table rather than from the network.
"""

from readily_engine.catalog.licence_table import (
    LICENCE_OBLIGATIONS,
    is_licence_file,
    is_notice_file,
)
from readily_engine.catalog.manifest import MANIFEST_PATH, CatalogEntry

# Baked in beside the manifest (ADR 0003 §1): the same path resolves in the
# repo and in the app bundle, so the Engine never fetches a licence text.
LICENSES_DIR = MANIFEST_PATH.parent / "licenses"


def licence_text(licence: str) -> str:
    """The bundled canonical text for an allowlisted licence id."""
    return (LICENSES_DIR / f"{licence}.txt").read_text(encoding="utf-8")


def licence_text_for(entry: CatalogEntry) -> str:
    """Bundled terms, with a sourced holder line when upstream supplied none."""
    text = licence_text(entry.license)
    obligations = LICENCE_OBLIGATIONS[entry.license]
    if obligations.requires_holder_notice and not any(
        is_licence_file(file.path) for file in entry.files
    ):
        if entry.copyright_notice is None:
            raise ValueError(f"{entry.id} requires a holder notice but declares none")
        return (
            f"{obligations.display_name} License\n\n{entry.copyright_notice}\n\n{text}"
        )
    return text


def files_the_store_writes(entry: CatalogEntry) -> dict[str, str]:
    """The files the store generates beside a promoted model, by name.

    `LICENSE` carries the bundled text unless the entry pins upstream's own
    licence file, which is the better copy: hash-verified and carrying its
    own copyright lines. For MIT/BSD without that file, the declared holder
    line is written above the stock terms. `Notice` carries the exact
    attribution string the licence prescribes (Llama §1.b.iii) unless the
    entry pins upstream's own, which was checked when the entry was added to
    say exactly that: the store never writes over a pinned file.
    """
    obligations = LICENCE_OBLIGATIONS[entry.license]
    written: dict[str, str] = {}
    if not any(is_licence_file(file.path) for file in entry.files):
        written["LICENSE"] = licence_text_for(entry)
    if obligations.notice is not None and not any(
        is_notice_file(file.path) for file in entry.files
    ):
        written["Notice"] = obligations.notice
    return written
