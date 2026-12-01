from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ir_engine.generator import generate_project
from ir_engine.validator import validate_project

ROOT = Path(__file__).resolve().parents[1]
IR_PATH = ROOT / "ir" / "example-ir.json"


class SocketGenerationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="socket-generation-")
        self.path = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _socket_ir(self) -> dict:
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
        return ir

    def test_fixed_length_socket_project_assembles_all_transactions(self) -> None:
        ir_path = self.path / "socket-ir.json"
        ir_path.write_text(
            json.dumps(self._socket_ir(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        project = self.path / "socket-project"

        generate_project(ir_path, project)

        impl = (
            project
            / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter"
        )
        frame_codec = (impl / "socket/SocketFrameCodec.java").read_text(
            encoding="utf-8"
        )
        self.assertIn("public static final int HEADER_LENGTH = 16;", frame_codec)
        self.assertIn("public static final int LENGTH_BYTES = 4;", frame_codec)
        self.assertTrue((impl / "socket/SocketServer.java").is_file())

        socket_construct = (impl / "config/SocketConstruct.java").read_text(
            encoding="utf-8"
        )
        self.assertIn('router.register("TX_A"', socket_construct)
        self.assertIn("ExampleQuerySocketHandler", socket_construct)
        self.assertNotIn("ExampleQueryController", socket_construct)

        application_construct = (
            impl / "config/ApplicationConstruct.java"
        ).read_text(encoding="utf-8")
        self.assertIn("new SocketServer(gateway, port).start();", application_construct)
        self.assertNotIn("ExampleQuery", application_construct)

        self.assertFalse((impl / "config/BusinessConstruct.java").exists())
        self.assertFalse((impl / "controller/MethodLevelRouter.java").exists())

        report = validate_project(ir_path, project)
        self.assertTrue(
            report["passed"],
            json.dumps(report, ensure_ascii=False, indent=2),
        )


    def _binary_frame_ir(self) -> dict:
        ir = self._socket_ir()
        ir["communications"][0]["socket"] = {
            "framing": "BINARY_FRAME",
            "transactionCodeField": "Cmd",
            "headerBytes": 24,
            "trailerBytes": 1,
            "payloadLengthField": "PacketSize",
            "messageLengthField": "DataSize",
            "connectionMode": "SHORT",
            "timeoutSeconds": 60,
            "frameFields": [
                {
                    "name": "Message Type",
                    "lengthBytes": 4,
                    "role": "MESSAGE_TYPE",
                    "constant": "1001",
                    "padding": "LEFT",
                    "encoding": "ASCII",
                },
                {
                    "name": "MsgID",
                    "lengthBytes": 8,
                    "role": "SEQUENCE",
                    "padding": "LEFT",
                    "encoding": "ASCII",
                },
                {
                    "name": "Cmd",
                    "lengthBytes": 4,
                    "role": "TRANSACTION_CODE",
                    "padding": "LEFT",
                    "encoding": "ASCII",
                },
                {
                    "name": "PacketSize",
                    "lengthBytes": 8,
                    "role": "PAYLOAD_LENGTH",
                    "padding": "LEFT",
                    "encoding": "ASCII",
                },
                {
                    "name": "Packet",
                    "lengthBytes": 0,
                    "role": "PAYLOAD",
                    "padding": "NONE",
                    "encoding": "ASCII",
                },
                {
                    "name": "EndSign",
                    "lengthBytes": 1,
                    "role": "TRAILER",
                    "constant": "0",
                    "encoding": "ASCII",
                },
            ],
        }
        return ir

    def test_binary_frame_project_uses_ordered_frame_codec(self) -> None:
        ir_path = self.path / "binary-frame-ir.json"
        ir_path.write_text(
            json.dumps(self._binary_frame_ir(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        project = self.path / "binary-frame-project"

        generate_project(ir_path, project)

        impl = (
            project
            / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter"
        )
        frame_codec = (impl / "socket/BinaryFrameCodec.java").read_text(
            encoding="utf-8"
        )
        self.assertIn("public static final int FRAME_PREFIX_LENGTH = 24;", frame_codec)
        self.assertIn("public static final int FRAME_TRAILER_LENGTH = 1;", frame_codec)
        self.assertIn(
            'new Segment("Cmd", 4, "TRANSACTION_CODE", null, "LEFT")',
            frame_codec,
        )
        self.assertIn('new Segment("Packet", 0, "PAYLOAD", null, "NONE")', frame_codec)
        self.assertFalse((impl / "socket/SocketFrameCodec.java").exists())

        socket_construct = (impl / "config/SocketConstruct.java").read_text(
            encoding="utf-8"
        )
        self.assertIn(".socket.BinaryFrameCodec;", socket_construct)
        self.assertIn("new BinaryFrameCodec()", socket_construct)

        server = (impl / "socket/SocketServer.java").read_text(encoding="utf-8")
        self.assertIn("BinaryFrameCodec frameCodec = new BinaryFrameCodec()", server)
        self.assertIn("TRAILER_BYTES = 1", server)

        report = validate_project(ir_path, project)
        self.assertTrue(
            report["passed"],
            json.dumps(report, ensure_ascii=False, indent=2),
        )


if __name__ == "__main__":
    unittest.main()