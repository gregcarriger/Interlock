"""Strict argument schemas: one per tool, and nothing is guessed.

`ToolSchema.validate()` either returns a new, clean copy of the arguments or raises
`SchemaError`. That copy is what gets checked AND what gets passed to the tool, so
there is no gap between the two.

Argument types:
  tag        the plant tag a call acts on (exact spelling, no normalizing)
  tag_value  the new value for that tag
  number     any other finite number
  id         a short identifier such as WO-4471
  text       free text (always scanned for injection)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from interlock.strictjson import check_keys

_TAG = re.compile(r"[A-Z0-9][A-Z0-9-]{0,31}")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_TYPES = ("tag", "tag_value", "number", "id", "text")


class SchemaError(ValueError):
    """The arguments are not exactly what the tool declares."""


def finite_number(value: Any) -> Optional[float]:
    """The value as a float, or None. Strings and booleans are not numbers."""
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


@dataclass(frozen=True)
class Arg:
    type: str
    required: bool = True
    choices: Tuple[str, ...] = ()
    max_length: int = 2000

    def __post_init__(self):
        if self.type not in _TYPES:
            raise ValueError(f"unknown argument type {self.type!r}")

    def clean(self, name: str, value: Any) -> Any:
        if self.type in ("number", "tag_value"):
            number = finite_number(value)
            if number is None:
                raise SchemaError(f"'{name}' must be a finite number")
            return number
        if type(value) is not str:
            raise SchemaError(f"'{name}' must be a string")
        if self.type == "tag" and not _TAG.fullmatch(value):
            raise SchemaError(f"'{name}' is not a valid tag name")
        if self.type == "id" and not _ID.fullmatch(value):
            raise SchemaError(f"'{name}' is not a valid identifier")
        if len(value) > self.max_length:
            raise SchemaError(f"'{name}' is longer than {self.max_length} characters")
        if self.choices and value not in self.choices:
            raise SchemaError(f"'{name}' must be one of: {', '.join(self.choices)}")
        return value


@dataclass(frozen=True)
class ToolSchema:
    args: Dict[str, Arg] = field(default_factory=dict)

    def __post_init__(self):
        types = [a.type for a in self.args.values()]
        if types.count("tag") > 1 or types.count("tag_value") > 1:
            raise ValueError("a tool may declare at most one tag and one tag_value")
        if "tag_value" in types and not any(a.type == "tag" and a.required for a in self.args.values()):
            raise ValueError("a tag_value needs a required tag")

    def name_of(self, arg_type: str) -> Optional[str]:
        return next((n for n, a in self.args.items() if a.type == arg_type), None)

    def validate(self, arguments: Any) -> Dict[str, Any]:
        if type(arguments) is not dict:
            raise SchemaError("arguments must be a plain object")
        given = dict(arguments)
        if any(type(k) is not str for k in given):
            raise SchemaError("argument names must be strings")
        unknown = sorted(set(given) - set(self.args))
        if unknown:
            raise SchemaError(f"unknown argument(s): {', '.join(repr(u[:40]) for u in unknown)}")
        missing = [n for n, a in self.args.items() if a.required and n not in given]
        if missing:
            raise SchemaError(f"missing argument(s): {', '.join(missing)}")
        return {n: self.args[n].clean(n, given[n]) for n in self.args if n in given}

    def json_schema(self) -> dict:
        """The same declaration as JSON Schema, to show a model. Only `validate()` enforces it."""
        properties = {}
        for name, arg in self.args.items():
            properties[name] = {"type": "number" if arg.type in ("number", "tag_value") else "string"}
            if arg.choices:
                properties[name]["enum"] = list(arg.choices)
        return {"type": "object", "properties": properties, "additionalProperties": False,
                "required": [name for name, arg in self.args.items() if arg.required]}

    @classmethod
    def from_dict(cls, d: dict, where: str = "schema") -> "ToolSchema":
        args = {}
        for name, spec in d.items():
            check_keys(spec, ("type", "required", "choices", "max_length"), f"{where}.{name}")
            if type(spec.get("required", True)) is not bool:
                raise ValueError(f"{where}.{name}.required must be true or false")
            if not isinstance(spec.get("choices", []), list) or not all(type(c) is str for c in spec.get("choices", [])):
                raise ValueError(f"{where}.{name}.choices must be a list of texts")
            args[name] = Arg(spec.get("type", ""), spec.get("required", True),
                             tuple(spec.get("choices", ())), spec.get("max_length", 2000))
        return cls(args)
