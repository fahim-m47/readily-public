"""The Catalog Manifest: the definitive description of the Catalog, parsed.

`catalog/manifest.json` is baked into the release (ADR 0003 §1) — there is no
runtime catalog fetch, so "a compromised catalog host swaps a model URL" is
structurally impossible and this file is the whole trust root for what the
Engine will download and run. The models below are the schema: CI validates
the committed manifest by parsing it with exactly the code the Engine parses
it with, so a manifest that passes is one the Engine can read.

Everything here is offline and pure: no filesystem beyond reading the given
path, no network, no model loading.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

from readily_engine.catalog.controls import (
    ChoiceControl,
    Control,
    ControlValue,
    Overrides,
    Refusal,
    engine_controls,
    refuse_a_long_first_block,
)
from readily_engine.catalog.licence_table import LICENCE_OBLIGATIONS
from readily_engine.generation import Parameters

# ADR 0003 §1: the manifest ships at `catalog/manifest.json`, declared as an
# app resource in `tauri.conf.json`. Resolved from the package so the same
# path finds the repo checkout's copy and the bundle's.
MANIFEST_PATH = Path(__file__).resolve().parents[4] / "catalog" / "manifest.json"

# Voice References are Engine resources, unlike webview-facing Voice Previews.
REFERENCE_ROOT = MANIFEST_PATH.parent / "references"

_ENTRY_NAME = r"^[a-z0-9]+(-[a-z0-9]+)*$"
_ENTRY_TAG = r"^[a-z0-9]+([.-][a-z0-9]+)*$"
_SHA256 = r"^[0-9a-f]{64}$"
_GIT_COMMIT = r"^[0-9a-f]{40}$"
_HF_REPO = r"^[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*$"
_PREVIEW_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_VOICE_ID = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"


class Tier(StrEnum):
    """The Catalog's editorial label for what a Voice Model is *for*, as the
    picker's pill renders it (CONTEXT.md). Curated, not computed, and
    deliberately not a scale: a model is instant or it is expressive."""

    INSTANT = "instant"
    EXPRESSIVE = "expressive"


class Strict(BaseModel):
    """Unknown keys are refused throughout: a misspelled tunable that is
    silently dropped is a tunable that does nothing, and a baked manifest has
    no runtime to report it."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Source(Strict):
    """Where an entry's files come from, pinned so they cannot move.

    ADR 0003 §2 pins twice: the repo is named with an immutable revision
    commit, and every file carries its SHA-256. A branch or tag would be
    exactly the pin a compromised upstream can quietly re-point.
    """

    hf_repo: str = Field(pattern=_HF_REPO)
    revision: str = Field(pattern=_GIT_COMMIT)

    @property
    def page_url(self) -> str:
        """The Hugging Face page for the pinned revision."""
        return f"https://huggingface.co/{self.hf_repo}/tree/{self.revision}"


class LicenceAttribution(Strict):
    """Reader-facing attribution facts for a licence that asks for them."""

    creator: str = Field(min_length=1)
    copyright_notice: str = Field(min_length=1)
    modified: bool = Field(strict=True)

    @field_validator("creator", "copyright_notice")
    @classmethod
    def attribution_text_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("attribution text is blank")
        return value


# The file `store/` leaves inside a broken promoted directory it could not
# retire, and reads as "not installed". Named here so `model_file_path` can
# refuse an artifact that would pass for it.
BROKEN_MARKER = ".broken"


def model_file_path(value: str) -> str:
    """Validate one relative path the Engine will download and promote.

    The download step relies on this rule: a path that could name `../` or
    a glob would open the model store to writes outside the model directory.
    """
    # `store/` joins this onto the model directory. A path that climbs
    # out of it writes wherever it likes, hash-verified all the way.
    segments = value.split("/")
    if (
        not value
        or "\\" in value
        or any(segment in ("", ".", "..") for segment in segments)
    ):
        raise ValueError(
            "file paths are relative and never climb out of the model directory"
        )
    # `download/` hands these to huggingface_hub as allow-patterns,
    # which are fnmatch globs. A path that is also a pattern could
    # match more than the one file the manifest names (B1).
    if any(wildcard in value for wildcard in "*?[]"):
        raise ValueError("file paths name exact files, never glob patterns")
    # `store/` leaves `BROKEN_MARKER` at the top of a promoted directory it
    # found corrupt and could not retire, and reads its presence as "not
    # installed". An artifact of that name would look like the marker, in
    # any spelling: the reader's volume ignores case.
    if segments[0].casefold() == BROKEN_MARKER:
        raise ValueError(
            f"file paths never start with {BROKEN_MARKER}, the store's own marker"
        )
    return value


def _bundled_clip_path(value: str, *, kind: str, suffix: str) -> str:
    if not all(_PREVIEW_SEGMENT.fullmatch(segment) for segment in value.split("/")):
        raise ValueError(
            f"{kind} paths are relative and name a file inside the bundled {kind} root"
        )
    if not value.endswith(suffix):
        raise ValueError(f"{kind} clips are {suffix}")
    return value


def preview_clip_path(value: str) -> str:
    """Validate one relative path to a bundled Voice Preview clip.

    Built out of a Voice's id, so an id that could climb out is refused by
    the schema this rule guards.
    """
    # This one goes on the wire and the webview turns it into a URL it
    # loads audio from. A path that climbs out, or one that starts `//`
    # and becomes protocol-relative, would be the UI fetching from
    # somewhere other than the app bundle — which the privacy invariant
    # forbids outright. One container, so the shell has one `<audio>` story
    # (ADR 0004 §4 already spends afconvert's AAC lane on Export).
    return _bundled_clip_path(value, kind="preview", suffix=".m4a")


def reference_clip_path(value: str) -> str:
    """Validate one relative path to a bundled Voice reference clip.

    This one never goes on the wire — the Engine decodes it and hands the
    samples to the model in memory — but it is still a path a hand-edited
    manifest could point outside the bundle, so it gets the preview rule.
    WAV, because the Engine reads it with the standard library: mlx-audio's
    own decoder is the SciPy path ADR 0006 keeps out of the shipped Engine.
    """
    return _bundled_clip_path(value, kind="reference", suffix=".wav")


class ManifestFile(Strict):
    """One file the Engine downloads and hash-verifies before promoting it.

    The Engine fetches exactly the files named here, never "the whole repo"
    (threat model B1), so an upstream that gains a malicious extra file
    gains nothing.
    """

    path: str
    sha256: str = Field(pattern=_SHA256)
    size_bytes: int = Field(gt=0)

    @field_validator("path")
    @classmethod
    def path_stays_inside_the_model_directory(cls, value: str) -> str:
        return model_file_path(value)


class ReferenceAttribution(LicenceAttribution):
    """Where a Voice Reference clip came from, when it is not Readily's own.

    A clip cut from a consented speech corpus ships under that corpus's
    licence, and the same allowlist that admits weights admits clips (ADR
    0009, clip amendment). Only a licence that asks for reader-facing
    attribution has anything to say here, so `license` is held to that,
    and `source` is the corpus page the credit points a reader at.
    """

    license: str = Field(min_length=1)
    source: HttpUrl

    @field_validator("license")
    @classmethod
    def the_licence_is_one_that_asks_for_a_credit(cls, value: str) -> str:
        obligations = LICENCE_OBLIGATIONS.get(value)
        if obligations is None:
            raise ValueError(
                f"{value!r} is not on the Catalog's redistributable licence "
                f"allowlist ({', '.join(sorted(LICENCE_OBLIGATIONS))})"
            )
        if not obligations.requires_attribution:
            raise ValueError(
                f"{value} asks for no reader-facing attribution, so a clip "
                "under it is Readily's own: declare attribution null"
            )
        return value


class VoiceReference(Strict):
    """The bundled WAV a Voice is conditioned on, its verbatim transcript and
    the exact bytes it must be. `attribution` is the clip's credit when it
    came from a consented corpus, and `null` for a clip Readily recorded
    itself."""

    clip: str
    text: str
    attribution: ReferenceAttribution | None
    sha256: str = Field(pattern=_SHA256)

    @field_validator("clip")
    @classmethod
    def clip_names_a_file_inside_the_bundled_reference_root(cls, value: str) -> str:
        return reference_clip_path(value)

    @field_validator("text")
    @classmethod
    def text_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a reference transcript cannot be blank")
        return value


class Voice(Strict):
    """One named speaking identity an entry offers (CONTEXT.md).

    `preview` names this Voice's bundled Voice Preview clip — the clip that
    lets a Voice be auditioned before its Voice Model is downloaded (ADR 0003
    consequences). It is `None` until a clip has been made.
    """

    # One path segment, because a clip is spelled
    # `<name>/<tag>/<id>.m4a` and sweeps orphans from that one directory. An
    # id carrying a `/` would scatter one entry's clips across several
    # parents, and the sweep would silently leave the ones it never looked in.
    id: str = Field(pattern=_VOICE_ID)
    name: str = Field(min_length=1)
    language: str = Field(min_length=1)
    reference: VoiceReference | None = None
    preview: str | None = None

    @field_validator("preview")
    @classmethod
    def preview_names_a_clip_inside_the_bundled_preview_root(
        cls, value: str | None
    ) -> str | None:
        return None if value is None else preview_clip_path(value)


# What each pause policy version keeps around the trimmed speech, in ms.
# Version 1 cut on the active frame; version 2 keeps a quiet release or a
# breath. A new version needs a row here, `LATEST_PAUSE_POLICY_VERSION`, the
# `Literal` on `pause_policy_version`.
_TRIM_MARGIN_MS = {1: 0, 2: 40}
LATEST_PAUSE_POLICY_VERSION = 2


class PausePolicy(Strict):
    """Assembly settings frozen with a Narration, independent of Segment keys.

    Pause values are saved with the version, so a later Catalog edit cannot
    move a saved Narration's timeline. Keep old versions executable for
    replay and Export.
    """

    pause_policy_version: Literal[1, 2] = LATEST_PAUSE_POLICY_VERSION
    pause_sentence_ms: int = Field(ge=0)
    pause_paragraph_break_ms: int = Field(ge=0)

    @property
    def trim_margin_ms(self) -> int:
        return _TRIM_MARGIN_MS[self.pause_policy_version]


class Tunables(PausePolicy):
    """The per-entry chunker and assembler settings ADR 0002 puts in the
    Catalog entry rather than in the pipeline, because they are properties of
    the model: how much text it narrates well in one pass, and how long its
    pauses want to be."""

    chunk_budget_chars: int = Field(gt=0)
    first_block_chars: int = Field(gt=0)

    @property
    def pause_policy(self) -> PausePolicy:
        """Snapshot only assembly settings, without the chunker's budgets."""
        return PausePolicy(**self.model_dump(include=set(PausePolicy.model_fields)))

    @model_validator(mode="after")
    def the_first_block_is_short(self) -> Self:
        refuse_a_long_first_block(self.model_dump())
        return self


class DerivedFile(Strict):
    """A file the store writes beside a pinned ONNX export at install: the
    export's bytes with `outputs` appended to its graph's output list, so
    a lane can read a tensor the export computes but does not expose (ADR
    0011). Derived rather than fetched, so it carries no pin: the store
    rebuilds it from the verified source whenever the file on disk is not
    what it would write.
    """

    path: str
    source: str
    outputs: tuple[str, ...] = Field(min_length=1)

    @field_validator("path", "source")
    @classmethod
    def paths_stay_inside_the_model_directory(cls, value: str) -> str:
        return model_file_path(value)


class CatalogEntry(Strict):
    """One Voice Model in the Catalog, identified `name:tag`.

    Tags name variants, not versions (ADR 0003 §5): `version` increments on a
    weight bump, so History rows stay meaningful and Segment-cache keys never
    let cached audio cross a change in the weights that made it. Every field
    is one the app reads: to download and verify the files, to run them, to
    show the reader what the model is and what licence it comes under.
    """

    name: str = Field(pattern=_ENTRY_NAME)
    tag: str = Field(pattern=_ENTRY_TAG)
    # Whether a bare `name` resolves to this tag (ADR 0003 §5).
    default_tag: bool
    display_name: str = Field(min_length=1)
    version: int = Field(ge=1, strict=True)
    tier: Tier
    # The Architecture the entry runs on: an id `loading/registry.py` names
    # (ADR 0014). The parser cannot check it resolves — `catalog/` imports
    # nothing from `loading/` — so Engine boot
    # refuse one the registry does not know. Off the wire, like the runtime
    # it implies (CONTEXT.md).
    architecture: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
    # Whether an Architecture that streams its decoder should, kept off the wire.
    # Qwen's streaming decoder starts cold at every Block until upstream
    # fixes reference priming; the ONNX Architectures ignore it.
    decode_mode: Literal["streaming", "non-streaming"] = "streaming"
    # The knobs this entry pins for its Architecture, which is what says which
    # names and values are valid: `loading/parameters.py` checks them at
    # Engine boot, since the parser cannot.
    generation_parameters: Parameters = Field(default_factory=dict)
    parameters: dict[str, Control] = Field(default_factory=dict)
    # Whether the seed decides this entry's draws, so it offers the Seed dial.
    seeded: bool
    ram_class_gb: float = Field(gt=0, allow_inf_nan=False)
    # One string from the allow-list in `licence_table.py` (ADR 0009): the
    # whole of what the Catalog says about a model's terms. What the licence
    # obliges Readily to carry comes from that table, never from the entry.
    license: str = Field(min_length=1)
    # What upstream's licence file writes above the terms, for a licence that
    # is the holder's notice (MIT, BSD); the store writes it when upstream
    # pins no licence file of its own.
    copyright_notice: str | None
    attribution: LicenceAttribution | None
    source: Source
    derived_files: tuple[DerivedFile, ...] = ()
    files: list[ManifestFile] = Field(min_length=1)
    voices: list[Voice] = Field(min_length=1)
    default_voice: str
    tunables: Tunables

    @property
    def id(self) -> str:
        return f"{self.name}:{self.tag}"

    @property
    def download_bytes(self) -> int:
        """What accepting this entry costs the user in disk and bandwidth."""
        return sum(file.size_bytes for file in self.files)

    @property
    def derived_bytes(self) -> int:
        """What the store writes beside the download at install: a copy of
        each derived file's source (ADR 0011), give or take the few dozen
        bytes of its appended tail."""
        sizes = {file.path: file.size_bytes for file in self.files}
        return sum(sizes[derived.source] for derived in self.derived_files)

    @field_validator("license")
    @classmethod
    def the_licence_is_one_readily_may_hand_a_reader(cls, value: str) -> str:
        if value not in LICENCE_OBLIGATIONS:
            raise ValueError(
                f"licence {value!r} is not on the Catalog's redistributable "
                f"licence allowlist ({', '.join(sorted(LICENCE_OBLIGATIONS))})"
            )
        return value

    @model_validator(mode="after")
    def the_notice_is_declared_when_the_licence_is_one(self) -> Self:
        if self.copyright_notice is None:
            if LICENCE_OBLIGATIONS[self.license].requires_holder_notice:
                raise ValueError(
                    f"{self.license} is the holder's notice, so copyright_notice "
                    "must say what upstream's licence file writes above its terms"
                )
        elif not self.copyright_notice.strip():
            raise ValueError("copyright_notice is blank; declare it null instead")
        return self

    @model_validator(mode="after")
    def the_attribution_matches_the_licence(self) -> Self:
        needs_attribution = LICENCE_OBLIGATIONS[self.license].requires_attribution
        if needs_attribution and self.attribution is None:
            raise ValueError(
                f"{self.license} asks for reader-facing attribution, so "
                "attribution must declare it"
            )
        if not needs_attribution and self.attribution is not None:
            raise ValueError(
                f"{self.license} asks for no reader-facing attribution, so "
                "attribution must be null"
            )
        return self

    @model_validator(mode="after")
    def files_are_named_once_each(self) -> Self:
        reject_duplicates(file.path for file in self.files)
        return self

    @model_validator(mode="after")
    def derived_files_come_from_pinned_ones_and_shadow_none(self) -> Self:
        pinned = {file.path for file in self.files}
        for derived in self.derived_files:
            if derived.source not in pinned:
                raise ValueError(
                    f"{derived.path} derives from {derived.source}, which is not pinned"
                )
        reject_duplicates([*pinned, *(derived.path for derived in self.derived_files)])
        return self

    @model_validator(mode="after")
    def declared_parameters_are_inputs_this_entry_sets(self) -> Self:
        settable = self.generation_parameters.keys() | {"decode_mode"}
        if unsupported := self.parameters.keys() - settable:
            raise ValueError(
                f"parameters are not set by this entry: {sorted(unsupported)}"
            )
        modes = self.parameters.get("decode_mode")
        if modes is not None:
            known = set(get_args(type(self).model_fields["decode_mode"].annotation))
            if not isinstance(modes, ChoiceControl) or set(modes.choices) - known:
                raise ValueError(f"decode_mode must choose among {sorted(known)}")
        return self

    def voice(self, voice_id: str) -> Voice:
        """The Voice this entry offers under `voice_id`."""
        for voice in self.voices:
            if voice.id == voice_id:
                return voice
        raise ValueError(f"{self.id} offers no voice {voice_id!r}")

    @property
    def control_schema(self) -> dict[str, Control]:
        return {**engine_controls(self.seeded), **self.parameters}

    @property
    def control_values(self) -> Overrides:
        """This entry's own value for every control it sets itself."""
        own = {
            "decode_mode": self.decode_mode,
            **self.generation_parameters,
            **self.tunables.model_dump(),
        }
        return {name: own[name] for name in self.control_schema if name in own}

    def compose(self, overrides: Overrides) -> "Effective":
        """Refuse an override this entry does not take, else resolve every input."""
        schema = self.control_schema
        for name, value in overrides.items():
            if (declaration := schema.get(name)) is None:
                raise Refusal(f"This Voice takes no setting named {name}.")
            declaration.validate_value(value)
        # Before model_validate, so a long first Block reaches the route as a Refusal.
        refuse_a_long_first_block(self.tunables.model_dump() | overrides)
        return Effective(
            entry=self.model_copy(
                update={
                    "decode_mode": overrides.get("decode_mode", self.decode_mode),
                    "generation_parameters": self._knobs(overrides),
                    "tunables": Tunables.model_validate(
                        self.tunables.model_dump() | _taken(overrides, Tunables)
                    ),
                }
            ),
            seed=_seed(overrides.get("seed")),
        )

    def _knobs(self, overrides: Overrides) -> Parameters:
        # A cleared knob is left out, as if the entry never pinned it. The
        # webview's JSON sends `1.0` as `1`, so a real knob's whole number is
        # made a float again: the derived seed hashes the value as written.
        knobs = dict(self.generation_parameters)
        for name in knobs.keys() & overrides.keys():
            value = overrides[name]
            if value is None:
                del knobs[name]
            elif isinstance(value, bool | str):
                raise Refusal(f"{self.control_schema[name].label} must be a number.")
            elif isinstance(value, int) and self.parameters[name].kind == "number":
                knobs[name] = float(value)
            else:
                knobs[name] = value
        return knobs

    @model_validator(mode="after")
    def every_control_default_lies_inside_its_declaration(self) -> Self:
        schema = self.control_schema
        for name, value in self.control_values.items():
            schema[name].validate_value(value)
        return self

    @model_validator(mode="after")
    def voices_are_named_once_each(self) -> Self:
        reject_duplicates(voice.id for voice in self.voices)
        return self

    @model_validator(mode="after")
    def the_default_voice_is_one_this_entry_offers(self) -> Self:
        if self.default_voice not in {voice.id for voice in self.voices}:
            raise ValueError(f"default_voice {self.default_voice!r} is not offered")
        return self


def _taken(overrides: Overrides, model: type[BaseModel]) -> Overrides:
    return {name: overrides[name] for name in model.model_fields if name in overrides}


def _seed(value: ControlValue) -> int | None:
    """The seed override, which `validate_value` has already held to a whole
    number."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise Refusal("Seed must be a whole number.")
    return value


@dataclass(frozen=True)
class Effective:
    """One Catalog entry with a Voice's overrides composed over its defaults."""

    entry: CatalogEntry
    seed: int | None

    @property
    def values(self) -> Overrides:
        seed = {"seed": self.seed} if self.entry.seeded else {}
        return {**self.entry.control_values, **seed}


class Manifest(Strict):
    """The parsed Catalog Manifest."""

    # A Catalog reference naming what a fresh install narrates with. Explicit
    # rather than "the first entry", so an edit that reorders the list
    # cannot silently change the default.
    default_model: str
    # A Catalog reference naming the instant-Tier entry the shell offers as
    # the way out of a wait on an expressive Narration. Named for the same
    # reason `default_model` is; `None` when the Catalog carries nothing to
    # escape to.
    default_fast_model: str | None = None
    models: list[CatalogEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def entries_are_identified_once_each(self) -> Self:
        reject_duplicates(entry.id for entry in self.models)
        return self

    @model_validator(mode="after")
    def every_name_has_exactly_one_default_tag(self) -> Self:
        # A bare name must always resolve (ADR 0003 §5), and must resolve to
        # one thing.
        defaults: dict[str, list[str]] = {}
        for entry in self.models:
            defaults.setdefault(entry.name, [])
            if entry.default_tag:
                defaults[entry.name].append(entry.tag)
        for name, tags in defaults.items():
            if len(tags) != 1:
                raise ValueError(
                    f"{name!r} has {len(tags)} default tags; exactly one is required"
                )
        return self

    def find(self, entry_id: str) -> CatalogEntry | None:
        """Look an entry up by its full `name:tag` identity."""
        return next((e for e in self.models if e.id == entry_id), None)

    def resolve(self, reference: str) -> CatalogEntry | None:
        """Resolve a Catalog reference: `name:tag` names one entry, and a
        bare `name` resolves to that name's default tag (ADR 0003 §5)."""
        if ":" in reference:
            return self.find(reference)
        return next(
            (e for e in self.models if e.name == reference and e.default_tag), None
        )

    @model_validator(mode="after")
    def the_default_model_resolves(self) -> Self:
        if self.resolve(self.default_model) is None:
            raise ValueError(
                f"default_model {self.default_model!r} does not resolve to an entry"
            )
        return self

    @property
    def default_entry(self) -> CatalogEntry:
        """What a fresh install narrates with."""
        entry = self.resolve(self.default_model)
        if entry is None:  # unreachable: validated at parse time
            raise LookupError(self.default_model)
        return entry

    @model_validator(mode="after")
    def the_default_fast_model_resolves(self) -> Self:
        if self.default_fast_model is not None and (
            self.resolve(self.default_fast_model) is None
        ):
            raise ValueError(
                f"default_fast_model {self.default_fast_model!r} does not resolve "
                "to an entry"
            )
        return self

    @property
    def default_fast_entry(self) -> CatalogEntry | None:
        """The Voice Model offered as the escape from a wait, if any."""
        return (
            None
            if self.default_fast_model is None
            else self.resolve(self.default_fast_model)
        )


def reject_duplicates(values: Iterable[str]) -> None:
    """Refuse two values that name the same thing — including two that only
    case-folding tells apart.

    Case-folded, because these values become file paths: a Voice's id spells
    its preview clip and capture directory, and a manifest file path lands in
    the model directory. On APFS's default case-insensitive volumes,
    `Chelsie` and `chelsie` are one file, silently overwriting each other.
    """
    seen: dict[str, str] = {}
    for value in values:
        folded = value.casefold()
        if folded in seen:
            detail = (
                "appears more than once"
                if value == seen[folded]
                else f"collides with {seen[folded]!r} on a case-insensitive filesystem"
            )
            raise ValueError(f"{value!r} {detail}")
        seen[folded] = value


class CatalogError(ValueError):
    """The Catalog file names something the Engine may not run, and says which
    entry. Raised at start, before the Engine answers anything."""


def load_manifest(path: Path = MANIFEST_PATH) -> Manifest:
    """Read and validate the Catalog Manifest.

    Raises rather than degrading: a release whose baked manifest does not
    parse has no trustworthy answer to "what may I download", and CI calls
    this on the committed file precisely so that never ships. Each entry is
    checked on its own first, so a refusal names the entry (`name:tag`) and
    the field, for every entry that fails, not only the first.
    """
    raw: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    refusals: list[str] = []
    entries = raw.get("models") if isinstance(raw, dict) else None
    for position, entry in enumerate(entries if isinstance(entries, list) else []):
        try:
            CatalogEntry.model_validate(entry)
        except ValidationError as error:
            label = _label(entry, position)
            refusals.extend(
                f"{label}: {_where(entry, problem['loc'])}{problem['msg']}"
                for problem in error.errors(include_url=False)
            )
    if refusals:
        raise CatalogError("\n".join(refusals))
    try:
        return Manifest.model_validate(raw)
    except ValidationError as error:
        raise CatalogError(str(error)) from error


def _label(entry: JsonValue, position: int) -> str:
    if isinstance(entry, dict) and {"name", "tag"} <= entry.keys():
        return f"{entry['name']}:{entry['tag']}"
    return f"models[{position}]"


def _where(entry: JsonValue, location: tuple[int | str, ...]) -> str:
    """`files: kokoro.onnx: sha256: ` for a failure in one file, so a refusal
    reads in the entry's own words rather than as a list position."""
    words: list[str] = []
    here = entry
    for part in location:
        here = _inside(here, part)
        named = here.get("path") or here.get("id") if isinstance(here, dict) else None
        words.append(str(named) if isinstance(part, int) and named else str(part))
    return "".join(f"{word}: " for word in words)


def _inside(value: JsonValue, part: int | str) -> JsonValue:
    if isinstance(value, dict):
        return value.get(part) if isinstance(part, str) else None
    if isinstance(value, list) and isinstance(part, int) and part < len(value):
        return value[part]
    return None
