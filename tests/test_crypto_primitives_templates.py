from __future__ import annotations

import unittest

from ir_engine.templating import TemplateEngine

CONTEXT = {
    "package": "com.example.gjjadapter.utils.crypto",
    "base_package": "com.example.gjjadapter",
}


class CryptoPrimitiveTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = TemplateEngine(profile_subdir="spring-boot")
        cls.rendered: dict[str, str] = {}
        for name in (
            "utils_crypto_CryptoPrimitives.java.tpl",
            "utils_crypto_CipherResult.java.tpl",
            "utils_crypto_Sm4EcbCodec.java.tpl",
            "utils_crypto_GeneratedCryptoPrimitives.java.tpl",
            "utils_crypto_SymmetricCryptoProvider.java.tpl",
            "utils_crypto_CryptoBoundary.java.tpl",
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

    def test_cipher_result_carries_iv_and_tag(self) -> None:
        text = self.rendered["utils_crypto_CipherResult.java.tpl"]
        self.assertIn("private String iv", text)
        self.assertIn("private String tag", text)
        self.assertIn("getIv", text)
        self.assertIn("getTag", text)

    def test_sm4_codec_uses_bouncycastle_not_hutool(self) -> None:
        text = self.rendered["utils_crypto_Sm4EcbCodec.java.tpl"]
        self.assertNotIn("cn.hutool", text)
        self.assertIn("org.bouncycastle.jce.provider.BouncyCastleProvider", text)
        self.assertIn("SM4/ECB/PKCS5Padding", text)

    def test_generated_primitives_implement_jce_and_bc(self) -> None:
        text = self.rendered["utils_crypto_GeneratedCryptoPrimitives.java.tpl"]
        self.assertIn("implements CryptoPrimitives", text)
        self.assertIn("org.bouncycastle.crypto.engines.SM2Engine", text)
        self.assertIn('MessageDigest.getInstance("SM3"', text)
        self.assertIn("GCMParameterSpec", text)
        self.assertIn("DESede", text)
        self.assertIn("sm2p256v1", text)
        self.assertNotIn("cn.hutool", text)

    def test_symmetric_provider_dispatches_standard_algorithms(self) -> None:
        text = self.rendered["utils_crypto_SymmetricCryptoProvider.java.tpl"]
        self.assertIn('SCHEME = "SYMMETRIC"', text)
        self.assertIn("aesEncrypt", text)
        self.assertIn("desEdeEncrypt", text)
        self.assertIn("sm4Encrypt", text)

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

    def test_crypto_boundary_facade(self) -> None:
        text = self.rendered["utils_crypto_CryptoBoundary.java.tpl"]
        self.assertIn("class CryptoBoundary", text)
        self.assertIn("public String decrypt(", text)
        self.assertIn("CipherResult encrypt(", text)
        self.assertIn("isEncryptOn", text)

    def test_spring_application_construct_wires_crypto_beans(self) -> None:
        engine = TemplateEngine(profile_subdir="spring-boot")
        text = engine.render(
            "skeleton/config_ApplicationConstruct.java.tpl",
            {
                "package": "com.example.gjjadapter.config",
                "base_package": "com.example.gjjadapter",
                "socket_config_imports_spring": "",
                "socket_config_beans": "",
                "crypto_config_imports_spring": (
                    "import com.example.gjjadapter.utils.crypto.CryptoBoundary;\n"
                ),
                "crypto_config_beans": (
                    "\n    @Bean\n    public CryptoBoundary cryptoBoundary("
                    "CryptoConfig cryptoConfig, RegionProfile profile) {\n"
                    "        return new CryptoBoundary(cryptoConfig, profile);\n    }\n"
                ),
            },
        )
        self.assertIn("cryptoBoundary", text)
        self.assertIn("adapter.crypto.aes-key", text)
        self.assertIn("setAesKey", text)
        self.assertIn("setCryptoIv", text)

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

    def test_entry_crypto_template_uses_raw_body(self) -> None:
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
            },
        )
        self.assertIn("@RequestBody String rawBody", text)
        self.assertIn("CryptoBoundary", text)
        self.assertIn("SECRET_HEADER", text)
        self.assertIn("new JsonMessageCodec()", text)


if __name__ == "__main__":
    unittest.main()