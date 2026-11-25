from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ir_engine.artifact_contract import (  # noqa: E402
    ARTIFACT_NAME_FIELDS,
    ARTIFACT_ROLE_LAYERS,
    LAYER_CHECK_ROLES,
)
from ir_engine.managed import (  # noqa: E402
    END_MARKER,
    END_MARKER_RE,
    START_MARKER_RE,
    end_marker,
    start_marker,
)
from ir_engine.rendering import (  # noqa: E402
    accessor_lines,
    field_java_type,
    field_javadoc,
    nested_dto_class_name,
    nested_field_definitions,
)


def _field(
    *,
    name: str = "field",
    target: str = "STRING",
    item_type: str | None = None,
    sub_fields: list[dict] | None = None,
    encrypted_payload: bool = False,
) -> dict:
    type_info = {
        "targetType": target,
        "documentType": "Char(10)",
    }
    if item_type:
        type_info["itemType"] = item_type
    field = {
        "name": name,
        "description": "测试字段",
        "required": False,
        "type": type_info,
        "subFields": sub_fields or [],
    }
    if encrypted_payload:
        field["encryptedPayload"] = True
    return field


class RenderingPrimitiveTests(unittest.TestCase):
    def test_field_types_match_generator_contract(self):
        self.assertEqual(("String", set()), field_java_type(_field()))
        self.assertEqual(
            ("BigDecimal", {"java.math.BigDecimal"}),
            field_java_type(_field(target="DECIMAL")),
        )
        self.assertEqual(
            ("Map<String, Object>", {"java.util.Map"}),
            field_java_type(_field(target="OBJECT")),
        )
        self.assertEqual(("byte[]", set()), field_java_type(_field(target="BINARY")))
        self.assertEqual(
            ("String", set()),
            field_java_type(_field(encrypted_payload=True)),
        )

    def test_nested_object_fields_prefer_inner_class(self):
        nested = {"Order.buyer": "OrderBuyerDto", "Order.items": "OrderItemsDto"}
        self.assertEqual(
            ("OrderBuyerDto", set()),
            field_java_type(
                _field(name="buyer", target="OBJECT"), nested, "Order"
            ),
        )
        self.assertEqual(
            ("List<OrderItemsDto>", {"java.util.List"}),
            field_java_type(
                _field(name="items", target="ARRAY", item_type="OBJECT"),
                nested,
                "Order",
            ),
        )

    def test_nested_definitions_only_cover_object_and_object_arrays(self):
        fields = [
            _field(name="plain"),
            _field(
                name="buyer",
                target="OBJECT",
                sub_fields=[_field(name="name")],
            ),
            _field(
                name="items",
                target="ARRAY",
                item_type="OBJECT",
                sub_fields=[_field(name="sku")],
            ),
            _field(
                name="tags",
                target="ARRAY",
                item_type="STRING",
                sub_fields=[_field(name="unused")],
            ),
        ]

        definitions = nested_field_definitions(fields, "Order")

        self.assertEqual(
            [("Order.buyer", "OrderBuyerDto"), ("Order.items", "OrderItemsDto")],
            [(key, inner) for key, inner, _sub in definitions],
        )
        self.assertEqual("OrderBuyerDto", nested_dto_class_name("Order", "buyer"))

    def test_recursive_nested_definitions_include_deeper_levels(self):
        field = _field(
            name="detail",
            target="OBJECT",
            sub_fields=[
                _field(
                    name="inner",
                    target="OBJECT",
                    sub_fields=[_field(name="value")],
                )
            ],
        )

        definitions = nested_field_definitions([field], "Order", recursive=True)

        self.assertEqual(
            [
                ("Order.detail", "OrderDetailDto"),
                ("OrderDetailDto.inner", "OrderDetailDtoInnerDto"),
            ],
            [(key, inner) for key, inner, _sub in definitions],
        )

    def test_accessors_and_javadoc_are_shared_verbatim(self):
        lines = accessor_lines("String", "referenceNo")
        self.assertIn("    public String getReferenceNo() {", lines)
        self.assertIn("        this.referenceNo = referenceNo;", lines)

        doc = field_javadoc(_field(name="referenceNo"))
        self.assertTrue(doc.startswith("    /**"))
        self.assertIn("文档类型: Char(10)", doc)
        self.assertIn("是否必填: 否", doc)

    def test_managed_markers_round_trip_through_parser(self):
        start = start_marker("business-stub")
        self.assertEqual("// ir-engine:managed:start business-stub", start)
        self.assertEqual(END_MARKER, end_marker())
        self.assertIsNotNone(START_MARKER_RE.match(start))
        self.assertIsNotNone(END_MARKER_RE.match(end_marker()))

    def test_artifact_contract_matches_blueprint_specs(self):
        from project_distiller.generation_blueprint import (
            ARTIFACT_SPECS,
            LAYER_CHECK_SPECS,
        )

        self.assertEqual(
            {(role, layer) for role, layer, _name in ARTIFACT_SPECS},
            set(ARTIFACT_ROLE_LAYERS.items()),
        )
        self.assertEqual(
            {role for role, _layer, _name in ARTIFACT_SPECS},
            set(ARTIFACT_NAME_FIELDS),
        )
        self.assertEqual(dict(LAYER_CHECK_SPECS), LAYER_CHECK_ROLES)


if __name__ == "__main__":
    unittest.main()