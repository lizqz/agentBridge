from __future__ import annotations

import unittest
from types import SimpleNamespace

from ir_engine import generator
from ir_engine.templating import TemplateEngine

CRYPTO_VALUES = generator._crypto_skeleton_values(
    SimpleNamespace(
        ir={"cryptography": {"policies": [{"schemeId": "ENVELOPE_SM2_SM4"}]}},
        project={"basePackage": "com.example.gjjadapter"},
    )
)

CONTEXT = {
    "package": "com.example.gjjadapter.utils.crypto",
    "base_package": "com.example.gjjadapter",
    **CRYPTO_VALUES,
}


class CryptoPrimitiveTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = TemplateEngine(profile_subdir="spring-boot")
        cls.rendered: dict[str, str] = {}
        for name in (
            "utils_crypto_CryptoPrimitives.java.tpl",
            "utils_crypto_CipherResult.java.tpl",
            "utils_crypto_CipherSuite.java.tpl",
            "utils_crypto_GeneratedCryptoPrimitives.java.tpl",
            "utils_crypto_SymmetricCryptoProvider.java.tpl",
            "utils_crypto_StaticSm4EcbCryptoProvider.java.tpl",
            "utils_crypto_EnvelopeCryptoProvider.java.tpl",
            "utils_crypto_CryptoTransport.java.tpl",
            "config_RegionProfile.java.tpl",
            "utils_crypto_CryptoConfig.java.tpl",
        ):
            text = cls.engine.render("skeleton/" + name, CONTEXT)
            cls.rendered[name] = text

    def test_all_templates_fully_rendered(self) -> None:
        for name, text in self.rendered.items():
            self.assertNotIn("${", text, f"{name} 仍含未替换占位符")

    def test_crypto_primitives_has_standard_default_methods(self) -> None:
        text = self.rendered["utils_crypto_CryptoPrimitives.java.tpl"]
        self.assertIn("default String aesEncrypt", text)
        self.assertIn("default String aesDecrypt", text)
        self.assertIn("default String desEdeEncrypt", text)
        self.assertIn("default String desEdeDecrypt", text)
        self.assertIn("default String sm3Hash", text)
        self.assertIn("default String symmetricEncrypt", text)
        self.assertIn("未实现的载荷算法", text)

    def test_cipher_result_carries_iv_and_tag(self) -> None:
        text = self.rendered["utils_crypto_CipherResult.java.tpl"]
        self.assertIn("private String iv", text)
        self.assertIn("private String tag", text)
        self.assertIn("getIv", text)
        self.assertIn("getTag", text)

    def test_cipher_suite_is_immutable_value_object(self) -> None:
        text = self.rendered["utils_crypto_CipherSuite.java.tpl"]
        self.assertIn("public final class CipherSuite", text)
        for field in ("scheme", "algorithm", "mode", "keyHex", "ivHex", "randomIv"):
            self.assertIn(f"private final String {field}" if field != "randomIv"
                          else "private final boolean randomIv", text)
        self.assertIn("withKey", text)
        self.assertIn("effectiveIv", text)
        self.assertIn("freshIv", text)
        # 值对象只做参数承载与 IV 策略，不直接持有密码学实现。
        self.assertNotIn("Cipher.getInstance", text)

    def test_generated_primitives_implement_jce_and_bc(self) -> None:
        text = self.rendered["utils_crypto_GeneratedCryptoPrimitives.java.tpl"]
        self.assertIn("implements CryptoPrimitives", text)
        self.assertIn("org.bouncycastle.crypto.engines.SM2Engine", text)
        self.assertIn('MessageDigest.getInstance("SM3"', text)
        self.assertIn("GCMParameterSpec", text)
        self.assertIn("DESede", text)
        self.assertIn("sm2p256v1", text)
        self.assertIn("sm4EncryptHex", text)
        self.assertIn("aesEncryptHex", text)
        self.assertNotIn("cn.hutool", text)

    def test_symmetric_provider_delegates_to_cipher_suite(self) -> None:
        text = self.rendered["utils_crypto_SymmetricCryptoProvider.java.tpl"]
        self.assertIn('SCHEME = "SYMMETRIC"', text)
        self.assertIn("CipherSuite", text)
        self.assertIn("symmetricEncrypt", text)
        self.assertIn("symmetricDecrypt", text)
        self.assertIn("suite.effectiveIv(iv)", text)
        self.assertIn("suite.freshIv(primitives)", text)

    def test_static_sm4_provider_uses_suite_mode(self) -> None:
        text = self.rendered["utils_crypto_StaticSm4EcbCryptoProvider.java.tpl"]
        self.assertIn("CipherSuite", text)
        self.assertIn("suite.getMode()", text)
        self.assertIn("symmetricDecrypt", text)
        # 静态 SM4-ECB 不再自带一套解密实现。
        self.assertNotIn("Cipher.getInstance", text)

    def test_envelope_provider_reuses_suite_with_session_key(self) -> None:
        text = self.rendered["utils_crypto_EnvelopeCryptoProvider.java.tpl"]
        self.assertIn("suite.withKey(sessionKey)", text)
        self.assertIn("sm2Decrypt", text)
        self.assertIn("sessionKeyBytes", text)

    def test_region_profile_carries_standard_crypto_fields(self) -> None:
        text = self.rendered["config_RegionProfile.java.tpl"]
        self.assertIn("getAesKey", text)
        self.assertIn("getDesEdeKey", text)
        self.assertIn("getCryptoIv", text)
        self.assertIn("putCryptoAlgorithm", text)
        self.assertIn("cryptoMode", text)
        self.assertIn("cryptoPadding", text)

    def test_crypto_config_is_table_driven_with_family_aliases(self) -> None:
        text = self.rendered["utils_crypto_CryptoConfig.java.tpl"]
        self.assertIn("familyOf", text)
        self.assertIn("ENVELOPE_SM2_SM4", text)
        self.assertIn("STATIC_SM4_ECB", text)
        self.assertIn('"SYMMETRIC"', text)
        self.assertIn("SymmetricCryptoProvider", text)
        self.assertIn("NoopCryptoProvider.INSTANCE", text)
        self.assertIn("new CipherSuite(", text)
        self.assertIn("不支持的载荷算法", text)

    def test_crypto_transport_is_the_single_boundary(self) -> None:
        text = self.rendered["utils_crypto_CryptoTransport.java.tpl"]
        self.assertIn("class CryptoTransport", text)
        self.assertIn("SECRET_HEADER", text)
        self.assertIn("IV_HEADER", text)
        self.assertIn("public String decrypt(", text)
        self.assertIn("CipherResult encrypt(", text)
        self.assertIn("cryptoConfig.resolve(profile, transactionCode)", text)

    def test_spring_application_construct_wires_crypto_beans(self) -> None:
        engine = TemplateEngine(profile_subdir="spring-boot")
        text = engine.render(
            "skeleton/config_ApplicationConstruct.java.tpl",
            {
                "package": "com.example.gjjadapter.config",
                "base_package": "com.example.gjjadapter",
                "socket_config_imports_spring": "",
                "socket_config_beans": "",
                **CRYPTO_VALUES,
                "crypto_config_imports_spring": (
                    "import com.example.gjjadapter.utils.crypto.CryptoTransport;\n"
                ),
                "crypto_config_beans": (
                    "\n    @Bean\n    public CryptoTransport cryptoTransport("
                    "CryptoConfig cryptoConfig, RegionProfile profile) {\n"
                    "        return new CryptoTransport(cryptoConfig, profile);\n    }\n"
                ),
            },
        )
        self.assertIn("cryptoTransport", text)
        self.assertIn("config.getAesKey()", text)
        self.assertIn("config.getCryptoIv()", text)
        self.assertNotIn("@Value", text)

        from types import SimpleNamespace

        from ir_engine import generator

        ctx = SimpleNamespace(
            ir={
                "cryptography": {
                    "policies": [
                        {"transactionCode": "2132", "schemeId": "STATIC_SM4_ECB"}
                    ]
                },
                "communications": [],
                "fieldTables": [],
            },
            profile=SimpleNamespace(token_support=True),
        )
        apollo = generator._apollo_config_values(ctx)
        # 配置键与默认值收敛到 ApolloConfig，且必须与改造前一致。
        self.assertIn('${adapter.crypto.aes-key:}', apollo["apollo_config_fields"])
        self.assertIn("public String getAesKey()", apollo["apollo_config_getters"])

    def test_http_crypto_moved_to_transport_advice(self) -> None:
        text = self.engine.render(
            "crypto_message_advice.java.tpl",
            {
                "package": "com.example.gjjadapter.web",
                "base_package": "com.example.gjjadapter",
            },
        )
        self.assertIn("implements RequestBodyAdvice, ResponseBodyAdvice", text)
        self.assertIn("beforeBodyRead", text)
        self.assertIn("beforeBodyWrite", text)
        self.assertIn("CryptoTransport.SECRET_HEADER", text)
        self.assertIn("TRANSACTION_CODE", text)

    def test_has_any_crypto_covers_all_schemes(self) -> None:
        from ir_engine import skeleton

        for scheme in ("ENVELOPE_SM2_SM4", "STATIC_SM4_ECB", "SYMMETRIC", "ENVELOPE"):
            self.assertTrue(
                skeleton.has_any_crypto(
                    {"cryptography": {"policies": [{"schemeId": scheme}]}}
                )
            )
        self.assertFalse(
            skeleton.has_any_crypto(
                {"cryptography": {"policies": [{"schemeId": "NONE"}]}}
            )
        )
        self.assertFalse(skeleton.has_any_crypto({}))

    def test_entry_crypto_template_uses_raw_body_without_decrypt(self) -> None:
        engine = TemplateEngine(profile_subdir="spring-boot")
        text = engine.render(
            "entry_crypto.java.tpl",
            {
                "package": "com.example.gjjadapter.controller",
                "base_package": "com.example.gjjadapter",
                "entry_class": "QueryController",
                "interact_class": "QueryInteractImpl",
                "request_class": "QueryRequest",
                "response_class": "QueryResponse",
                "api_method": "query",
                "transaction_code": '"TX_A"',
                "communication_json": '""',
                "extra_imports": (
                    "import org.springframework.web.bind.annotation.RequestBody;"
                ),
                "class_annotations": "@RestController",
                "method_annotations": '    @PostMapping("/query")',
                "codec_class": "JsonMessageCodec",
                "request_validation": "",
            },
        )
        self.assertIn("@RequestBody String rawBody", text)
        self.assertIn("new JsonMessageCodec()", text)
        # 加解密已上移到传输层，控制器不再出现解密/加密调用。
        self.assertNotIn("decrypt(", text)
        self.assertNotIn("encrypt(", text)
        self.assertNotIn("CryptoTransport", text)


class SocketApplicationConstructTemplateTests(unittest.TestCase):
    """SOCKET 入口下 ApplicationConstruct 的模板渲染回归用例。

    旧用例 ``test_spring_application_construct_wires_crypto_beans`` 直接手工传
    ``socket_config_beans=""``，绕过了 ``_socket_skeleton_values``，因此没能覆盖
    「SOCKET + 无加密」时 socket_config_beans 真正含值、且把配置读取收敛到
    ``ApolloConfig`` 的渲染路径——这正是 ``${crypto_param}`` 泄漏进生成物却没有被 CI 拦截的原因。
    """

    @staticmethod
    def _socket_only_ir() -> dict:
        return {
            "generationDecisions": {
                "project": {"basePackage": "com.example.gjjadapter"},
                "artifactNames": [
                    {
                        "transactionCode": "2132",
                        "classBaseName": "Tx2132",
                        "requestClassName": "Tx2132Request",
                        "responseClassName": "Tx2132Response",
                        "interactClassName": "Tx2132InteractImpl",
                        "managerClassName": "Tx2132Manager",
                        "apiMethodName": "tx2132",
                    }
                ],
            },
            "communications": [
                {
                    "communicationId": "TX2132_COMMUNICATION",
                    "transactionCodes": ["2132"],
                    "entryType": "SOCKET",
                    "messageFormat": "XML",
                    "characterEncoding": "GBK",
                    "socket": {},
                }
            ],
            "cryptography": {
                "policies": [{"transactionCode": "2132", "schemeId": "NONE"}]
            },
            "messageEnvelopes": [],
        }

    def test_socket_without_crypto_has_no_template_placeholders(self) -> None:
        from types import SimpleNamespace

        from ir_engine import generator, skeleton

        ir = self._socket_only_ir()
        ctx = SimpleNamespace(
            ir=ir,
            profile=SimpleNamespace(name="spring-boot"),
            project=ir["generationDecisions"]["project"],
        )

        socket_values = generator._socket_skeleton_values(ctx)
        beans = socket_values["socket_config_beans"]
        self.assertIn("socketGatewayServer", beans)
        self.assertNotIn("${crypto_param}", beans)
        self.assertNotIn("${crypto_arg}", beans)

        values = dict(socket_values)
        values.update(generator._crypto_skeleton_values(ctx))
        values["base_package"] = "com.example.gjjadapter"
        values["package"] = "com.example.gjjadapter.config"

        engine = TemplateEngine(profile_subdir="spring-boot")
        text = engine.render("skeleton/config_ApplicationConstruct.java.tpl", values)

        self.assertNotIn("${crypto_param}", text)
        self.assertNotIn("${crypto_arg}", text)
        # SOCKET bean 改为注入 ApolloConfig，不再散写 @Value。
        self.assertIn("ApolloConfig config", text)
        self.assertIn("config.getNodeNumber()", text)
        self.assertNotIn("@Value", text)
        # 无加密场景不应注入 CryptoTransport。
        self.assertNotIn("cryptoTransport", text)
        # 代码区不得残留任何模板占位符。
        self.assertEqual(skeleton.scan_template_placeholders(text), [])


class CryptoPolicyValidationTests(unittest.TestCase):
    def _validate(self, policy: dict) -> None:
        from ir_engine import skeleton

        skeleton.validate_crypto_policies(
            {"cryptography": {"policies": [policy]}}
        )

    def test_accepts_known_enum_values(self) -> None:
        self._validate(
            {
                "transactionCode": "TX_A",
                "schemeId": "SYMMETRIC",
                "algorithms": {"payloadCipher": "AES", "mode": "GCM"},
                "ivPolicy": "RANDOM_PER_MESSAGE",
                "ciphertextEncoding": "BASE64",
            }
        )

    def test_rejects_unknown_scheme(self) -> None:
        from ir_engine.common import IRValidationError

        with self.assertRaises(IRValidationError) as captured:
            self._validate({"transactionCode": "TX_B", "schemeId": "SM9_MAGIC"})
        self.assertIn("SM9_MAGIC", str(captured.exception))

    def test_rejects_unknown_cipher_and_mode(self) -> None:
        from ir_engine.common import IRValidationError

        with self.assertRaises(IRValidationError) as captured:
            self._validate(
                {
                    "transactionCode": "TX_C",
                    "schemeId": "SYMMETRIC",
                    "algorithms": {"payloadCipher": "BLOWFISH", "mode": "XTS"},
                }
            )
        message = str(captured.exception)
        self.assertIn("BLOWFISH", message)
        self.assertIn("XTS", message)

    def test_rejects_unknown_iv_policy_and_encoding(self) -> None:
        from ir_engine.common import IRValidationError

        with self.assertRaises(IRValidationError) as captured:
            self._validate(
                {
                    "transactionCode": "TX_D",
                    "schemeId": "STATIC_SM4_ECB",
                    "ivPolicy": "WHATEVER",
                    "ciphertextEncoding": "UTF8",
                }
            )
        message = str(captured.exception)
        self.assertIn("WHATEVER", message)
        self.assertIn("UTF8", message)


if __name__ == "__main__":
    unittest.main()
