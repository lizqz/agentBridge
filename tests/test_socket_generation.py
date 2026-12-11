from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ir_engine import skeleton
from ir_engine.generator import emit_project, generate_project, scaffold_project
from ir_engine.selftest import run_self_test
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


    def test_hades_ir_with_socket_uses_constructor_injected_entry(self) -> None:
        """hades + SOCKET：入口改为构造器注入，与 socket 注册代码的 new(...) 签名一致。"""
        ir = self._socket_ir()
        ir["generationDecisions"]["emitterProfile"] = "hades"
        ir_path = self.path / "hades-socket-ir.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        project = self.path / "hades-socket-project"

        manifest = generate_project(ir_path, project)

        # SOCKET 不再触发画像回退：仍是 hades，来源取 IR 决策。
        self.assertEqual(manifest["emitterProfile"], "hades")
        self.assertEqual(manifest["profileSource"], "ir")
        self.assertNotIn("profileFallback", manifest)

        scaffold = json.loads(
            (project / "scaffold-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(scaffold["emitterProfile"], "hades")
        self.assertEqual(scaffold["profileSource"], "ir")

        impl = (
            project
            / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter"
        )
        handler = (impl / "socket/ExampleQuerySocketHandler.java").read_text(
            encoding="utf-8"
        )
        # hades 入口用构造器注入，socket 注册代码可以按同一签名 new 出来。
        self.assertIn(
            "public ExampleQuerySocketHandler(ExampleQueryInteractImpl interact)",
            handler,
        )
        self.assertIn("this.interact = interact;", handler)
        self.assertNotIn("@Autowired", handler)
        socket_construct = (impl / "config/SocketConstruct.java").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "new ExampleQuerySocketHandler(\n"
            "                applicationContext.getBean(ExampleQueryInteractImpl.class))",
            socket_construct,
        )
        # hades 画像仍应保留 Comm* 基类。
        request_dto = next(project.rglob("ExampleQueryRequest.java")).read_text(
            encoding="utf-8"
        )
        self.assertIn("extends CommRequest", request_dto)

        report = validate_project(ir_path, project)
        # hades 依赖只在公司内网仓库，离线环境会跳过 Maven 编译；关键是不能有失败项。
        self.assertEqual(
            [item for item in report["checks"] if item["status"] == "failed"],
            [],
            json.dumps(report, ensure_ascii=False, indent=2),
        )
        compile_check = next(
            item for item in report["checks"] if item["id"] == "compile"
        )
        self.assertIn(compile_check["status"], {"passed", "skipped"})

        result = run_self_test(project, ir, "hades")
        if result.get("executed"):
            failed = [
                case for case in result.get("cases", [])
                if case.get("result") != "PASS"
            ]
            self.assertEqual(
                failed, [], json.dumps(result, ensure_ascii=False, indent=2)
            )

        # 显式 --profile hades 同样生成 hades 工程，scaffold/emit 结论一致。
        overridden = self.path / "hades-explicit-project"
        scaffold_project(ir_path, overridden, profile="hades")
        emit_project(ir_path, overridden, profile="hades")
        emitted = json.loads(
            (overridden / "generation-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(emitted["emitterProfile"], "hades")
        self.assertEqual(emitted["profileSource"], "cli")
        self.assertEqual(
            json.loads(
                (overridden / "scaffold-manifest.json").read_text(encoding="utf-8")
            )["emitterProfile"],
            "hades",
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

    def _no_crypto_ir(self) -> dict:
        ir = self._socket_ir()
        policy = ir["cryptography"]["policies"][0]
        policy["schemeId"] = "NONE"
        policy["algorithms"] = {
            "keyTransport": "NONE",
            "payloadCipher": "NONE",
            "mode": "NONE",
            "signature": "NONE",
        }
        policy["ciphertextEncoding"] = "NONE"
        policy["keyReferences"] = []
        policy.pop("sessionKey", None)
        return ir

    def _generate_socket_bean(self, ir: dict, name: str) -> tuple[Path, str]:
        ir_path = self.path / f"{name}.json"
        ir_path.write_text(
            json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        project = self.path / f"{name}-project"
        generate_project(ir_path, project, profile="spring-boot")
        bean = (
            project
            / "gjjadapter-service-impl/src/main/java/com/example/gjjadapter"
            / "config/ApplicationConstruct.java"
        ).read_text(encoding="utf-8")
        return ir_path, bean

    def test_socket_gateway_bean_replaces_crypto_placeholders(self) -> None:
        """有加密时 socket bean 必须把 CryptoTransport 渲染进去，不能残留模板占位符。"""
        ir_path, bean = self._generate_socket_bean(self._socket_ir(), "crypto-socket")
        self.assertIn("CryptoTransport cryptoTransport,", bean)
        self.assertIn("applicationContext, config.getNodeNumber(), cryptoTransport);", bean)
        self.assertNotIn("${crypto_param}", bean)
        self.assertNotIn("${crypto_arg}", bean)
        # 配置项统一由 ApolloConfig 提供，不再散写 @Value。
        self.assertIn("ApolloConfig config", bean)
        self.assertNotIn("@Value", bean)
        report = validate_project(ir_path, self.path / "crypto-socket-project")
        self.assertTrue(report["passed"], json.dumps(report, ensure_ascii=False)[:2000])

    def test_socket_gateway_bean_without_crypto_has_no_stray_comma(self) -> None:
        """未启用加解密时不出现 CryptoTransport 形参，也不留下多余逗号。"""
        ir_path, bean = self._generate_socket_bean(self._no_crypto_ir(), "none-crypto-socket")
        self.assertIn(
            "ApplicationContext applicationContext,\n"
            "            ApolloConfig config)",
            bean,
        )
        self.assertIn("applicationContext, config.getNodeNumber());", bean)
        self.assertNotIn("CryptoTransport", bean)
        # 只留 Spring 属性占位符，不能有 ${snake_case} 模板占位符。
        self.assertEqual(skeleton.scan_template_placeholders(bean), [])
        report = validate_project(ir_path, self.path / "none-crypto-socket-project")
        self.assertTrue(report["passed"], json.dumps(report, ensure_ascii=False)[:2000])

    def test_placeholder_scan_ignores_spring_value_expressions(self) -> None:
        """扫描只认 ${snake_case} 模板占位符，@Value 里的 Spring 表达式不算。"""
        spring_only = (
            '    public SocketGatewayServer socketGatewayServer(\n'
            '            @Value("${adapter.socket.node-number:}") String nodeNumber) {\n'
        )
        self.assertEqual(skeleton.scan_template_placeholders(spring_only), [])
        self.assertEqual(
            skeleton.scan_template_placeholders("        context,${crypto_param}\n"),
            [(1, "${crypto_param}")],
        )


if __name__ == "__main__":
    unittest.main()