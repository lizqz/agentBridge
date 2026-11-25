"""Shared Java code-enum rendering for full generation and blueprint extension.

Both the full-project generator and the incremental extender must produce the
same ``GeneratedCodeEnum.java`` content when the file is newly added, so the
rendering rules live here instead of being duplicated per path.
"""

from __future__ import annotations

from typing import Any

from ir_engine.common import java_string
from ir_engine.naming import pascal_identifier, value_constant
from ir_engine.templating import TemplateEngine

CODE_ENUM_CLASS = "GeneratedCodeEnum"
CODE_ENUM_TEMPLATE = "code-enum.java.tpl"


def _enum_blocks(code_tables: list[dict[str, Any]]) -> str:
    dimension_totals: dict[str, int] = {}
    for table in code_tables:
        dimension = str(table["dimensionName"])
        dimension_totals[dimension] = dimension_totals.get(dimension, 0) + 1

    used_types: set[str] = set()
    blocks: list[str] = []
    for table in code_tables:
        dimension = str(table["dimensionName"])
        type_name = pascal_identifier(dimension)
        if dimension_totals[dimension] > 1:
            role = str(table.get("codeSetRole") or "").strip().upper()
            type_name = (
                f"{type_name}{role.title()}"
                if role in {"SOURCE", "TARGET"}
                else pascal_identifier(table["codeSetId"])
            )
        candidate = type_name
        index = 2
        while candidate in used_types:
            candidate = f"{type_name}{index}"
            index += 1
        used_types.add(candidate)
        type_name = candidate

        used_values: set[str] = set()
        value_entries: list[str] = []
        values = table["values"]
        for position, value in enumerate(values, 1):
            suffix = "," if position < len(values) else ";"
            constant = value_constant(value["meaning"], value["code"], used_values)
            value_entries.append(
                f"        {constant}({java_string(value['code'])}, "
                f"{java_string(value['meaning'])}){suffix}"
            )

        description = (
            str(table.get("dimensionDescription") or dimension)
            .replace("*/", "* /")
            .replace("\n", " ")
        )
        blocks.append(
            "\n".join(
                [
                    "",
                    f"    /** {dimension}：{description} */",
                    f"    public enum {type_name} {{",
                    *value_entries,
                    "",
                    "        public static final String DIMENSION = "
                    f"{java_string(dimension)};",
                    "",
                    "        private final String code;",
                    "        private final String description;",
                    "",
                    f"        {type_name}(String code, String description) {{",
                    "            this.code = code;",
                    "            this.description = description;",
                    "        }",
                    "",
                    "        public String getCode() {",
                    "            return code;",
                    "        }",
                    "",
                    "        public String getDescription() {",
                    "            return description;",
                    "        }",
                    "",
                    f"        public static {type_name} fromCode(String code) {{",
                    f"            for ({type_name} item : values()) {{",
                    "                if (item.code.equals(code)) {",
                    "                    return item;",
                    "                }",
                    "            }",
                    "            return null;",
                    "        }",
                    "",
                    "        public static String descriptionOf(String code) {",
                    f"            {type_name} item = fromCode(code);",
                    "            return item == null ? null : item.description;",
                    "        }",
                    "    }",
                    "",
                ]
            )
        )
    return "".join(blocks)


def render_code_enum_source(
    code_tables: list[dict[str, Any]],
    *,
    package: str,
    class_name: str = CODE_ENUM_CLASS,
    engine: TemplateEngine | None = None,
) -> str:
    """Render ``GeneratedCodeEnum.java`` for a set of referenced code tables."""
    renderer = engine or TemplateEngine()
    return renderer.render(
        CODE_ENUM_TEMPLATE,
        {
            "package": package,
            "class_name": class_name,
            "blocks": _enum_blocks(code_tables),
        },
    )