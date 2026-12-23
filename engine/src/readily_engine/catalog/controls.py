"""Control declarations shared by override validation and the picker."""

import math
from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

type ControlValue = StrictBool | StrictInt | StrictFloat | StrictStr | None
type Overrides = dict[str, ControlValue]


class Refusal(ValueError):
    """A control value refused with a sentence the reader can act on: it names
    the dial by its label, and `PATCH /settings` sends it as the message of
    `422 invalid_control`."""


class Declaration(BaseModel):
    # Every field is on the wire, defaults included, so the generated
    # TypeScript types mark none of them optional.
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        json_schema_serialization_defaults_required=True,
    )

    label: str = Field(min_length=1)
    unit: str
    description: str = Field(min_length=1)


class Range(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        json_schema_serialization_defaults_required=True,
    )

    # `int | float` rather than `float`, so an integer control's bounds
    # serialize as `1`, not `1.0`, in the manifest and on the wire.
    min: int | float
    max: int | float | None
    min_exclusive: bool = Field(default=False, serialization_alias="minExclusive")

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.max is not None and self.min > self.max:
            raise ValueError("range minimum must not exceed maximum")
        return self

    def contains(self, value: float) -> bool:
        above_min = self.min < value if self.min_exclusive else self.min <= value
        return above_min and (self.max is None or value <= self.max)

    @property
    def allowed(self) -> str:
        """The range as the end of "must be …"."""
        if self.max is None and self.min_exclusive:
            return f"more than {self.min}"
        if self.max is None:
            return f"{self.min} or more"
        if self.min_exclusive:
            return f"more than {self.min} and at most {self.max}"
        return f"between {self.min} and {self.max}"


class NumberControl(Declaration):
    kind: Literal["integer", "number"]
    hard_range: Range = Field(serialization_alias="hardRange")
    recommended_range: Range | None = Field(
        default=None, serialization_alias="recommendedRange"
    )
    nullable: bool = False

    def validate_value(self, value: ControlValue) -> None:
        if value is None and self.nullable:
            return
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or (isinstance(value, float) and not math.isfinite(value))
        ):
            raise Refusal(f"{self.label} must be a number.")
        if self.kind == "integer" and not isinstance(value, int):
            raise Refusal(f"{self.label} must be a whole number.")
        if not self.hard_range.contains(value):
            raise Refusal(f"{self.label} must be {self.hard_range.allowed}.")

    @model_validator(mode="after")
    def the_recommendation_lies_inside_the_hard_range(self) -> Self:
        recommended = self.recommended_range
        if recommended is not None and (
            not self.hard_range.contains(recommended.min)
            or (recommended.max is None and self.hard_range.max is not None)
            or (
                recommended.max is not None
                and not self.hard_range.contains(recommended.max)
            )
        ):
            raise ValueError("recommended range must lie inside the hard range")
        return self


class ChoiceControl(Declaration):
    kind: Literal["choice"] = "choice"
    choices: list[str] = Field(min_length=1)

    def validate_value(self, value: ControlValue) -> None:
        if type(value) is not str or value not in self.choices:
            raise Refusal(f"{self.label} must be one of the choices it offers.")

    @model_validator(mode="after")
    def choices_are_named_once_each(self) -> Self:
        if len(set(self.choices)) != len(self.choices):
            raise ValueError("choices must be unique")
        return self


class BooleanControl(Declaration):
    kind: Literal["boolean"] = "boolean"

    def validate_value(self, value: ControlValue) -> None:
        if type(value) is not bool:
            raise Refusal(f"{self.label} must be on or off.")


type Control = Annotated[
    NumberControl | ChoiceControl | BooleanControl, Field(discriminator="kind")
]


def _readily_controls() -> dict[str, Control]:
    return {
        name: NumberControl(
            label=label,
            kind="integer",
            unit=unit,
            hard_range=Range(min=minimum, max=maximum),
            description=description,
        )
        for name, label, unit, minimum, maximum, description in (
            (
                "chunk_budget_chars",
                "Characters per Block",
                "characters",
                1,
                4096,
                "Text narrated in one pass. "
                "Shorter Blocks start sooner, longer ones flow better.",
            ),
            (
                "first_block_chars",
                "First Block characters",
                "characters",
                1,
                4096,
                "A shorter first Block starts playback sooner.",
            ),
            (
                "pause_sentence_ms",
                "Sentence pause",
                "ms",
                0,
                60000,
                "Silence between sentences.",
            ),
            (
                "pause_paragraph_break_ms",
                "Paragraph pause",
                "ms",
                0,
                60000,
                "Silence between paragraphs.",
            ),
        )
    }


READILY_CONTROLS: dict[str, Control] = _readily_controls()

_SEED = NumberControl(
    label="Seed",
    kind="integer",
    unit="",
    hard_range=Range(min=0, max=2**32 - 1),
    nullable=True,
    description=(
        "Automatic rolls a fresh seed. Set one to reproduce a Narration exactly."
    ),
)


def engine_controls(seeded: bool) -> dict[str, Control]:
    """The controls the Engine owns for one Catalog entry: `READILY_CONTROLS`,
    plus the seed when the entry is seeded (`CatalogEntry.seeded`)."""
    return {**READILY_CONTROLS, "seed": _SEED} if seeded else READILY_CONTROLS


def refuse_a_long_first_block(values: Mapping[str, object]) -> None:
    """Refuse, in the dials' own words, a First Block characters above Characters
    per Block. ADR 0002 §2: the first Block is one short inference so first audio
    arrives fast; longer than the budget, it is not a first Block. Dials save one
    at a time, so a reader moving the pair needs to know which one to move first."""
    first, budget = values.get("first_block_chars"), values.get("chunk_budget_chars")
    if isinstance(first, int) and isinstance(budget, int) and first > budget:
        raise Refusal(
            f"{READILY_CONTROLS['first_block_chars'].label} ({first}) cannot be "
            f"more than {READILY_CONTROLS['chunk_budget_chars'].label} ({budget})."
        )
