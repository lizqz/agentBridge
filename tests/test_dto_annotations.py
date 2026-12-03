
import json
import tempfile
import unittest
from pathlib import Path

from ir_engine.generator import _transaction_message_format, generate_project

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_IR = ROOT / "ir" / "example-ir.json"


def nested_request_ir() -> dict:
    ir = json.loads(EXAMPLE_IR.read_text(encoding="utf-8"))
    ir["fieldTables"][0]["requestFields"].append(
        {
            "name": "data",
            "description": "业务数据",
            "type": {"documentType": "Object", "targetType": "OBJECT"},
            "required": True,
            "subFields": [
                {
                    "name": "count",
                    "description": "总记录数",
                    "type": {"documentType": "int", "targetType": "INTEGER"},
                    "required": True,
                }
            ],
        }
    )
    return ir


class _DtoTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="dto-annotations-")
        self.root = Path(self.temp_dir.name)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def generate(self, ir: dict) -> Path:
        ir_path = self.root / "ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False), encoding="utf-8"
        )
        project = self.root / "project"
        generate_project(ir_path, project, profile="spring-boot")
        return project

    def set_formats(self, ir: dict, default: str) -> None:
        for communication in ir["communications"]:
            communication["messageFormat"] = default

    def dto_files(self, project: Path, direction: str) -> list[Path]:
        return sorted(project.rglob(f"src/main/java/**/{direction}/*.java"))

    def read_all(self, files: list[Path]) -> str:
        return "\n".join(path.read_text(encoding="utf-8") for path in files)


class DtoAnnotationTests(_DtoTestBase):
    def test_xml_dtos_use_jackson_xml_annotations(self) -> None:
        ir = nested_request_ir()
        self.set_formats(ir, "XML")
        # 文档原名与 Java 驼峰不同时，XML 标签必须保持文档大小写。
        table = ir["fieldTables"][0]
        table["requestPayloadName"] = "ExampleQueryRequest"
        table["requestFields"][0]["documentName"] = "RequestSerialNo"
        project = self.generate(ir)

        request_source = self.read_all(self.dto_files(project, "in"))
        self.assertIn(
            "com.fasterxml.jackson.dataformat.xml.annotation.JacksonXmlProperty",
            request_source,
        )
        self.assertIn("@JacksonXmlRootElement(localName = \"", request_source)
        self.assertIn(
            '@JacksonXmlRootElement(localName = "ExampleQueryRequest")',
            request_source,
        )
        self.assertIn(
            '@JacksonXmlProperty(localName = "RequestSerialNo")', request_source
        )
        self.assertIn('@JacksonXmlProperty(localName = "data")', request_source)
        self.assertIn('@JacksonXmlProperty(localName = "count")', request_source)
        self.assertNotIn("XStreamAlias", request_source)

        api_pom = next(project.rglob("*-service-api/pom.xml")).read_text(
            encoding="utf-8"
        )
        impl_pom = next(project.rglob("*-service-impl/pom.xml")).read_text(
            encoding="utf-8"
        )
        for pom in (api_pom, impl_pom):
            self.assertIn("jackson-dataformat-xml", pom)
            self.assertNotIn("xstream", pom)

    def test_json_is_default_and_uses_jackson_annotations(self) -> None:
        ir = nested_request_ir()
        self.set_formats(ir, "JSON")
        project = self.generate(ir)

        request_source = self.read_all(self.dto_files(project, "in"))
        self.assertIn("com.fasterxml.jackson.annotation.JsonProperty", request_source)
        self.assertIn('@JsonProperty(value = "data"', request_source)
        self.assertIn('@JsonProperty(value = "count"', request_source)
        self.assertNotIn("XStreamAlias", request_source)

        api_pom = next(project.rglob("*-service-api/pom.xml")).read_text(
            encoding="utf-8"
        )
        self.assertNotIn("xstream", api_pom)
        self.assertNotIn("jackson-dataformat-xml", api_pom)

    def test_message_format_is_resolved_per_transaction(self) -> None:
        ir = nested_request_ir()
        communications = ir["communications"]
        communications[0]["messageFormat"] = "XML"
        for communication in communications[1:]:
            communication["messageFormat"] = "JSON"
        project = self.generate(ir)

        first_transaction = ir["generationDecisions"]["artifactNames"][0]
        xml_request = next(
            project.rglob(f"*in/{first_transaction['requestClassName']}.java")
        )
        xml_source = xml_request.read_text(encoding="utf-8")
        self.assertIn("@JacksonXmlProperty", xml_source)
        self.assertNotIn("@JsonProperty", xml_source)

        json_transactions = [
            item
            for item in ir["generationDecisions"]["artifactNames"][1:]
            if item["transactionCode"] != first_transaction["transactionCode"]
        ]
        if json_transactions:
            json_request = next(
                project.rglob(
                    f"*in/{json_transactions[0]['requestClassName']}.java"
                )
            )
            json_source = json_request.read_text(encoding="utf-8")
            self.assertIn("@JsonProperty", json_source)
            self.assertNotIn("@JacksonXmlProperty", json_source)

    def test_message_head_base_classes_use_document_annotations(self) -> None:
        ir = nested_request_ir()
        self.set_formats(ir, "XML")
        code = ir["transactions"][0]["transactionCode"]
        ir["messageEnvelopes"] = [
            {
                "envelopeId": "COMMON_MESSAGE_ENVELOPE",
                "messageFormat": "XML",
                "appliesToTransactionCodes": [code],
                "wrapper": {
                    "rootElement": "message",
                    "headElement": "head",
                    "bodyElement": "body",
                    "fieldElement": "field",
                    "listElement": "item",
                    "nameAttribute": "name",
                },
                "requestHeadFields": [
                    {
                        "name": "SendDate",
                        "description": "发送方日期",
                        "type": {"documentType": "Char(8)", "targetType": "STRING"},
                        "required": True,
                    }
                ],
                "responseHeadFields": [
                    {
                        "name": "TxStatus",
                        "description": "交易状态",
                        "type": {"documentType": "Char(1)", "targetType": "STRING"},
                        "required": True,
                    }
                ],
            }
        ]
        project = self.generate(ir)

        request_base = next(project.rglob("in/base/BaseRequest.java")).read_text(
            encoding="utf-8"
        )
        response_base = next(project.rglob("out/base/BaseResponse.java")).read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "import com.fasterxml.jackson.dataformat.xml.annotation.JacksonXmlProperty;",
            request_base,
        )
        self.assertIn('@JacksonXmlProperty(localName = "SendDate")', request_base)
        self.assertIn('@JacksonXmlProperty(localName = "TxStatus")', response_base)

    def test_missing_or_unknown_message_format_falls_back_to_json(self) -> None:
        self.assertEqual(_transaction_message_format({}, "query"), "JSON")
        self.assertEqual(
            _transaction_message_format(
                {
                    "communications": [
                        {"transactionCode": "query", "messageFormat": "xml-ish"}
                    ]
                },
                "query",
            ),
            "JSON",
        )


def constraint_ir() -> dict:
    """构造带定长、枚举、格式、默认值与条件必填的请求字段。"""
    ir = json.loads(EXAMPLE_IR.read_text(encoding="utf-8"))
    ir["fieldTables"][0]["requestFields"][:0] = [
        {
            "name": "TransType",
            "description": "交易类型",
            "type": {"documentType": "Char(2)", "targetType": "STRING", "length": 2},
            "required": True,
            "enumValues": [
                {"code": "01", "meaning": "转账"},
                {"code": "02", "meaning": "查询"},
            ],
        },
        {
            "name": "SendDate",
            "description": "发送日期",
            "type": {"documentType": "Char(8)", "targetType": "STRING", "length": 8},
            "required": True,
            "formatHint": "yyyyMMdd",
            "note": "定长，右补空格",
        },
        {
            "name": "PayAmt",
            "description": "金额",
            "type": {
                "documentType": "DECIMAL(16,2)",
                "targetType": "DECIMAL",
                "length": 16,
                "precision": 16,
                "scale": 2,
            },
            "required": False,
            "note": "默认值：0.00",
        },
        {
            "name": "Memo",
            "description": "备注",
            "type": {"documentType": "Char(60)", "targetType": "STRING", "length": 60},
            "required": False,
            "requiredWhen": "当交易类型为01时必填",
        },
        {
            "name": "Extra",
            "description": "补充说明",
            "type": {"documentType": "Char(60)", "targetType": "STRING", "length": 60},
            "required": False,
            "requiredWhen": "当不存在的字段为XX时必填",
        },
    ]
    return ir


class DtoConstraintTests(_DtoTestBase):
    def request_source(self, ir: dict) -> str:
        project = self.generate(ir)
        return self.read_all(self.dto_files(project, "in"))

    def test_fixed_length_uses_min_max_and_padding(self) -> None:
        source = self.request_source(constraint_ir())
        self.assertIn("@Size(min = 8, max = 8)", source)
        self.assertIn("CommonUtil.padRight(SendDate, 8)", source)
        self.assertIn("import", source)
        self.assertIn(".utils.CommonUtil;", source)

    def test_inline_enum_becomes_pattern_and_javadoc(self) -> None:
        source = self.request_source(constraint_ir())
        self.assertIn('@Pattern(regexp = "^(?:01|02)$")', source)
        self.assertIn("可选值: 01-转账；02-查询", source)

    def test_format_hint_becomes_pattern(self) -> None:
        source = self.request_source(constraint_ir())
        self.assertIn('@Pattern(regexp = "^\\\\d{4}\\\\d{2}\\\\d{2}$")', source)

    def test_constant_default_value_is_initialized(self) -> None:
        source = self.request_source(constraint_ir())
        self.assertIn('private BigDecimal PayAmt = new BigDecimal("0.00");', source)

    def test_conditional_required_generates_runtime_validation(self) -> None:
        project = self.generate(constraint_ir())
        request_source = self.read_all(self.dto_files(project, "in"))
        self.assertIn("条件必填: 当交易类型为01时必填", request_source)
        self.assertIn("public void validate() {", request_source)
        self.assertIn(
            'if ("01".equals(this.TransType) && '
            "(this.Memo == null || this.Memo.isEmpty())) {",
            request_source,
        )
        self.assertIn("TODO 条件必填规则未能自动解析", request_source)
        entry_source = "\n".join(
            path.read_text(encoding="utf-8")
            for path in project.rglob("src/main/java/**/controller/*.java")
        )
        self.assertIn("request.validate();", entry_source)