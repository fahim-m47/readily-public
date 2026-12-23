"""The v1 wire's shared vocabulary, below both HTTP and the state it carries.

`server/wire.py` owns the HTTP surface — codes, messages, SSE framing. This
module owns what the rest of the Engine needs in order to *speak* v1 without
importing the server: the version stamped on every payload, the base every
body model is built on, and the one error envelope.
"""

from typing import TypedDict

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

WIRE_VERSION = 1


class Wire(BaseModel):
    """The base of every v1 body model: camelCase on the wire and snake_case
    in Python, frozen, and refusing a field it does not name."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        frozen=True,
    )


class WireError(TypedDict):
    """The only error shape v1 carries, in response bodies and in snapshots.

    Fixed sentences only: internal detail stays in the Engine log.
    """

    version: int
    code: str
    message: str


def wire_error(code: str, message: str) -> WireError:
    """Build the v1 error envelope's inner object."""
    return {"version": WIRE_VERSION, "code": code, "message": message}
