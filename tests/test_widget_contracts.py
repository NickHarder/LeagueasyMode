"""The widgets' TypeScript types say what the engine's JSON Schemas say.

Each schema in `overlay/web/` is held to its Pydantic model by a test beside the model's own. The
TypeScript that mirrors it is written by hand, and only a comment asked that it change too. This
reads those interfaces from their source and compares them, field by field, with the schemas: a
name, a null or an enumeration's value changed on either side alone fails here.

The types are read as text, since the gate has no Node. They keep to a few forms, one field a line,
and one this does not know fails the test rather than being passed over.
"""

import json
import re
from pathlib import Path
from typing import Final, NamedTuple

import pytest
from pydantic import JsonValue

WIDGETS_DIRECTORY: Final = Path(__file__).parents[1] / "overlay" / "web"
COMMENT_PATTERN: Final = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
INTERFACE_PATTERN: Final = re.compile(r"^export interface (\w+) \{\n(.*?)^\}", re.DOTALL | re.M)
FIELD_PATTERN: Final = re.compile(r"readonly (\w+\??): (.+);")
ALIAS_PATTERN: Final = re.compile(r"^export type (\w+) =([^;]+);", re.M)
VALUES_PATTERN: Final = re.compile(r"^export const (\w+) = \[([^\]]*)\] as const", re.M)
CHECKED_VALUES_PATTERN: Final = re.compile(r"new Set\(\[([^\]]*)\]\)")
QUOTED_PATTERN: Final = re.compile(r'"[^"]*"')
# A type of the TypeScript: one of an array's values, a list, a map by known names, or a plain name.
VALUES_OF_PATTERN: Final = re.compile(r"\(typeof (\w+)\)\[number\]")
LIST_PATTERN: Final = re.compile(r"readonly (\w+)\[\]")
MAP_PATTERN: Final = re.compile(r"Readonly<Partial<Record<(\w+), (\w+)>>>")
TYPESCRIPT_NAME_BY_SCHEMA_TYPE: Final = {
    "string": "string",
    "boolean": "boolean",
    "null": "null",
    "number": "number",
    "integer": "number",
}


class WidgetContract(NamedTuple):
    """A schema, the TypeScript file that mirrors it, and what else that file describes."""

    schema_name: str
    typescript_name: str
    # Interfaces that no part of the schema is: what a page asks for, or another answer's.
    other_interfaces: frozenset[str] = frozenset()


CONTRACTS: Final = (
    WidgetContract("overlay_state", "state"),
    WidgetContract(
        "game_summary", "summary_state", frozenset({"GameAccuracy", "SummaryScoreLine"})
    ),
    WidgetContract("roast_case", "case_state", frozenset({"CaseChoice"})),
    WidgetContract("engine_status", "status_state"),
)
each_contract = pytest.mark.parametrize(
    "contract", CONTRACTS, ids=[contract.schema_name for contract in CONTRACTS]
)


# A type is the members of its union, so that their order does not matter: {"number", "null"}.
type FieldType = frozenset[str]


def quoted_values(text: str) -> FieldType:
    return frozenset(QUOTED_PATTERN.findall(text))


def list_of(items: FieldType) -> FieldType:
    return frozenset({f"list of {sorted(items)}"})


def map_of(names: FieldType, values: FieldType) -> FieldType:
    return frozenset({f"map of {sorted(names)} to {sorted(values)}"})


class SchemaTypes:
    """A JSON Schema's models, each as its fields' types."""

    def __init__(self, schema: dict[str, JsonValue]) -> None:
        definitions = schema.get("$defs", {})
        assert isinstance(definitions, dict)
        self.definitions = definitions
        self.enumerations: set[FieldType] = set()
        models = {str(schema["title"]): schema, **definitions}
        self.fields_by_model = {
            name: self.fields_of(model)
            for name, model in models.items()
            if isinstance(model, dict) and "properties" in model
        }

    def fields_of(self, model: dict[str, JsonValue]) -> dict[str, FieldType]:
        # Every field is sent, one with a default too, so in the TypeScript none may be missing
        # ("name?"): what `required` leaves out is only what the engine need not be given.
        properties = model["properties"]
        assert isinstance(properties, dict)
        return {name: self.type_of(field) for name, field in properties.items()}

    def type_of(self, node: JsonValue) -> FieldType:
        match node:
            case {"$ref": str(reference)}:
                name = reference.removeprefix("#/$defs/")
                definition = self.definitions[name]
                assert isinstance(definition, dict)
                return frozenset({name}) if "properties" in definition else self.type_of(definition)
            case {"anyOf": list(choices)}:
                return frozenset[str]().union(*map(self.type_of, choices))
            case {"enum": list(values)}:
                enumeration = frozenset(json.dumps(value) for value in values)
                self.enumerations.add(enumeration)
                return enumeration
            case {"type": "array", "items": items}:
                return list_of(self.type_of(items))
            case {"type": "object", "propertyNames": names, "additionalProperties": values}:
                return map_of(self.type_of(names), self.type_of(values))
            case {"type": str(type_name)}:
                return frozenset({TYPESCRIPT_NAME_BY_SCHEMA_TYPE[type_name]})
        raise AssertionError(f"a part of the schema this test cannot read: {node}")


class TypeScriptTypes:
    """A TypeScript file's exported interfaces, each as its fields' types."""

    def __init__(self, source: str) -> None:
        code = COMMENT_PATTERN.sub("", source)
        self.values_by_name = {
            name: quoted_values(values) for name, values in VALUES_PATTERN.findall(code)
        }
        self.text_by_alias = dict[str, str](ALIAS_PATTERN.findall(code))
        self.fields_by_interface = {
            name: self.fields_of(name, body) for name, body in INTERFACE_PATTERN.findall(code)
        }
        self.checked_enumerations = {
            quoted_values(values) for values in CHECKED_VALUES_PATTERN.findall(code)
        }

    def fields_of(self, interface_name: str, body: str) -> dict[str, FieldType]:
        fields: dict[str, FieldType] = {}
        for line in filter(None, map(str.strip, body.splitlines())):
            field_match = FIELD_PATTERN.fullmatch(line)
            assert field_match, f"{interface_name} has a line this test cannot read: {line}"
            fields[field_match[1]] = self.type_of(field_match[2])
        return fields

    def type_of(self, text: str) -> FieldType:
        members = filter(None, map(str.strip, text.split("|")))
        return frozenset[str]().union(*map(self.member_type_of, members))

    def member_type_of(self, text: str) -> FieldType:
        if values_match := VALUES_OF_PATTERN.fullmatch(text):
            return self.values_by_name[values_match[1]]
        if list_match := LIST_PATTERN.fullmatch(text):
            return list_of(self.type_of(list_match[1]))
        if map_match := MAP_PATTERN.fullmatch(text):
            return map_of(self.type_of(map_match[1]), self.type_of(map_match[2]))
        if text in self.text_by_alias:
            return self.type_of(self.text_by_alias[text])
        assert QUOTED_PATTERN.fullmatch(text) or text.isidentifier(), (
            f"a type this test cannot read: {text}"
        )
        return frozenset({text})


def schema_types(contract: WidgetContract) -> SchemaTypes:
    schema_path = WIDGETS_DIRECTORY / f"{contract.schema_name}.schema.json"
    return SchemaTypes(json.loads(schema_path.read_text(encoding="utf-8")))


def typescript_types(contract: WidgetContract) -> TypeScriptTypes:
    typescript_path = WIDGETS_DIRECTORY / "src" / f"{contract.typescript_name}.ts"
    return TypeScriptTypes(typescript_path.read_text(encoding="utf-8"))


@each_contract
def test_the_typescript_describes_every_model_and_field_as_the_schema_does(
    contract: WidgetContract,
) -> None:
    fields_by_model = schema_types(contract).fields_by_model
    fields_by_interface = typescript_types(contract).fields_by_interface
    assert fields_by_interface.keys() - contract.other_interfaces == fields_by_model.keys()
    for name, fields in fields_by_model.items():
        assert fields_by_interface[name] == fields, name


@each_contract
def test_the_page_accepts_the_values_the_schema_lists(contract: WidgetContract) -> None:
    # What the page checks an answer against is a second list beside the type: one value short,
    # and it refuses every answer that has the value.
    assert typescript_types(contract).checked_enumerations <= schema_types(contract).enumerations
