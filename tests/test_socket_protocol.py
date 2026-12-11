from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ir_engine.generator import generate_project
from ir_engine.templating import TemplateEngine

ROOT = Path(__file__).resolve().parents[1]
IR_PATH = ROOT / "ir" / "example-ir.json"

FRAME_VALUES = {
    "package": "com.example.gjjadapter.socket",
    "header_bytes": "16",
    "length_bytes": "4",
    "frame_prefix_bytes": "20",
    "byte_order_big": "true",
    "length_includes_header": "false",
    "node_number": '""',
    "node_number_bytes": "6",
    "transaction_type_bytes": "1",
    "transaction_code_bytes": "7",
    "reserved_bytes": "2",
    "max_frame_bytes": "16777216",
    "sign_on_codes_java": 'java.util.Arrays.asList("BDC001")',
    "timeout_seconds": "30",
    "frame_codec_class": "SocketFrameCodec",
    "frame_trailer_bytes": "0",
    "frame_segments_java": "",
    "frame_layout_comment": "",
    "default_charset": '"UTF-8"',
    "payload_length_field": '""',
    "payload_length_offset": "0",
    "payload_length_bytes": "0",
    "message_length_offset": "-1",
    "message_length_bytes": "0",
}


class SocketProtocolTemplateTests(unittest.TestCase):
    def test_frame_codec_uses_document_layout(self) -> None:
        rendered = TemplateEngine().render(
            "skeleton/socket_SocketFrameCodec.java.tpl", FRAME_VALUES
        )

        self.assertIn("HEADER_LENGTH = 16", rendered)
        self.assertIn("LENGTH_BYTES = 4", rendered)
        self.assertIn(
            "FRAME_PREFIX_LENGTH = HEADER_LENGTH + LENGTH_BYTES", rendered
        )
        self.assertIn("SIGN_ON_CODES", rendered)
        self.assertIn("writeLength", rendered)

    def test_xml_codec_uses_field_attribute_and_txcode(self) -> None:
        rendered = TemplateEngine().render(
            "skeleton/utils_XmlMessageCodec.java.tpl",
            {
                "package": "com.example.gjjadapter.utils",
                "envelope_root": "message",
                "envelope_head": "head",
                "envelope_body": "body",
                "envelope_field": "field",
                "envelope_list": "field-list",
                "envelope_name_attribute": "name",
                "envelope_transaction_code": "TxCode",
            },
        )

        self.assertIn('TRANSACTION_CODE_FIELD = "TxCode"', rendered)
        self.assertIn('NAME_ATTRIBUTE = "name"', rendered)
        self.assertIn('ROOT_ELEMENT = "message"', rendered)
        self.assertIn('HEAD_ELEMENT = "head"', rendered)
        self.assertIn("InputSource", rendered)

    def test_socket_server_is_short_connection_with_timeout(self) -> None:
        rendered = TemplateEngine().render(
            "skeleton/socket_SocketServer.java.tpl", FRAME_VALUES
        )

        self.assertIn("setSoTimeout", rendered)
        self.assertIn("payloadLength", rendered)
        self.assertIn("handleOne", rendered)
        self.assertNotIn("while (true)", rendered)

    def test_generated_socket_project_contains_protocol_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            ir = json.loads(IR_PATH.read_text(encoding="utf-8"))
            ir["transactions"][0]["entryType"] = "SOCKET"
            communication = ir["communications"][0]
            communication["entryType"] = "SOCKET"
            communication["routingStrategy"] = "TRANSACTION_CODE"
            communication["messageFormat"] = "XML"
            communication["characterEncoding"] = "UTF-8"
            communication.pop("http", None)
            communication["socket"] = {
                "framing": "LENGTH_PREFIXED",
                "headerBytes": 16,
                "lengthHeaderBytes": 4,
                "byteOrder": "BIG_ENDIAN",
                "lengthIncludesHeader": False,
                "connectionMode": "SHORT",
                "timeoutSeconds": 30,
                "nodeNumberBytes": 6,
                "transactionTypeBytes": 1,
                "transactionCodeBytes": 7,
                "reservedBytes": 2,
                "signOnTransactionCodes": ["BDC001"],
                "transactionCodeField": "TxCode",
            }
            ir_path = Path(directory) / "socket-ir.json"
            ir_path.write_text(
                json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            project = Path(directory) / "project"
            generate_project(ir_path, project, profile="plain-java")

            scaffold = json.loads(
                (project / "scaffold-manifest.json").read_text(encoding="utf-8")
            )
            java_root = (
                project
                / scaffold["modules"]["impl"]
                / "src/main/java"
                / Path(*scaffold["basePackage"].split("."))
            )

            frame = (java_root / "socket/SocketFrameCodec.java").read_text(
                encoding="utf-8"
            )
            self.assertIn("HEADER_LENGTH = 16", frame)
            self.assertIn("LENGTH_BYTES = 4", frame)

            xml = (java_root / "utils/XmlMessageCodec.java").read_text(
                encoding="utf-8"
            )
            self.assertIn("TxCode", xml)
            self.assertIn("field", xml)

            server = (java_root / "socket/SocketServer.java").read_text(
                encoding="utf-8"
            )
            self.assertIn("setSoTimeout", server)
            self.assertNotIn("while (true)", server)


    def test_binary_frame_codec_reads_payload_length_from_layout(self) -> None:
        values = dict(FRAME_VALUES)
        values.update(
            {
                "frame_codec_class": "BinaryFrameCodec",
                "frame_prefix_bytes": "78",
                "frame_trailer_bytes": "1",
                "frame_segments_java": (
                    '        new Segment("Message Type", 4, "MESSAGE_TYPE", "1001", "LEFT"),\n'
                    '        new Segment("Cmd", 4, "TRANSACTION_CODE", null, "LEFT"),\n'
                    '        new Segment("PacketSize", 8, "PAYLOAD_LENGTH", null, "LEFT"),\n'
                    '        new Segment("Packet", 0, "PAYLOAD", null, "NONE"),\n'
                    '        new Segment("EndSign", 1, "TRAILER", "0", "NONE")'
                ),
                "frame_layout_comment": "Message Type(4) + Cmd(4) + PacketSize(8) + Packet[变长] + EndSign(1)",
                "payload_length_field": '"PacketSize"',
                "payload_length_offset": "16",
                "payload_length_bytes": "8",
                "message_length_offset": "-1",
                "message_length_bytes": "0",
            }
        )
        rendered = TemplateEngine().render(
            "skeleton/socket_BinaryFrameCodec.java.tpl", values
        )

        self.assertIn("FRAME_PREFIX_LENGTH = 78", rendered)
        self.assertIn("FRAME_TRAILER_LENGTH = 1", rendered)
        self.assertIn('new Segment("Cmd", 4, "TRANSACTION_CODE", null, "LEFT")', rendered)
        self.assertIn("payloadLength", rendered)
        self.assertIn("transactionCode", rendered)
        self.assertIn("PAYLOAD_LENGTH_OFFSET", rendered)


if __name__ == "__main__":
    unittest.main()