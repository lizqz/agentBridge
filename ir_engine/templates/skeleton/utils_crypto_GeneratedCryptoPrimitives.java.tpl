package ${package};

import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.Security;
import java.security.spec.AlgorithmParameterSpec;
import java.util.Base64;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.bouncycastle.asn1.gm.GMNamedCurves;
import org.bouncycastle.asn1.x9.X9ECParameters;
import org.bouncycastle.crypto.engines.SM2Engine;
import org.bouncycastle.crypto.params.ECDomainParameters;
import org.bouncycastle.crypto.params.ECPrivateKeyParameters;
import org.bouncycastle.crypto.params.ECPublicKeyParameters;
import org.bouncycastle.crypto.params.ParametersWithRandom;
import org.bouncycastle.jce.provider.BouncyCastleProvider;
import org.bouncycastle.math.ec.ECPoint;
import org.bouncycastle.util.encoders.Hex;

/**
 * 标准密码学原语实现：AES/DES/3DES 走 JDK JCE，SM2/SM3/SM4 走 BouncyCastle。
 * 约定：密钥与 IV 为 HEX；密文按 ciphertextEncoding 输出 HEX 或 BASE64；
 * 明文按 UTF-8 编码；SM2 采用 C1C3C2。
 */
public class GeneratedCryptoPrimitives implements CryptoPrimitives {
    private static final String PROVIDER = BouncyCastleProvider.PROVIDER_NAME;
    private static final String SM2_CURVE = "sm2p256v1";
    private static final SecureRandom RANDOM = new SecureRandom();

    /** 密文线上编码：HEX 或 BASE64；与 application.yml 的 ciphertext-encoding 同源。 */
    private final String ciphertextEncoding;

    public GeneratedCryptoPrimitives(String ciphertextEncoding) {
        this.ciphertextEncoding = "BASE64".equalsIgnoreCase(ciphertextEncoding)
                ? "BASE64" : "HEX";
    }

    static {
        if (Security.getProvider(PROVIDER) == null) {
            Security.addProvider(new BouncyCastleProvider());
        }
    }

    @Override
    public String sm2Encrypt(String plain, String publicKey) {
        try {
            SM2Engine engine = new SM2Engine(SM2Engine.Mode.C1C3C2);
            engine.init(true, new ParametersWithRandom(toPublicKey(publicKey), RANDOM));
            byte[] input = plain.getBytes(StandardCharsets.UTF_8);
            return encode(engine.processBlock(input, 0, input.length));
        } catch (Exception e) {
            throw new IllegalStateException("SM2 加密失败", e);
        }
    }

    @Override
    public String sm2Decrypt(String cipher, String privateKey) {
        try {
            SM2Engine engine = new SM2Engine(SM2Engine.Mode.C1C3C2);
            engine.init(false, toPrivateKey(privateKey));
            byte[] input = decode(cipher);
            byte[] plain = engine.processBlock(input, 0, input.length);
            return new String(plain, StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw new IllegalStateException("SM2 解密失败", e);
        }
    }

    @Override
    public String sm4Encrypt(String plain, String key, String mode, String iv) {
        return encrypt("SM4", mode, paddingFor(mode), plain, key, iv);
    }

    @Override
    public String sm4Decrypt(String cipher, String key, String mode, String iv) {
        return decrypt("SM4", mode, paddingFor(mode), cipher, key, iv);
    }

    @Override
    public String generateSessionKey(int byteLength) {
        byte[] key = new byte[byteLength];
        RANDOM.nextBytes(key);
        return Hex.toHexString(key);
    }

    @Override
    public String aesEncrypt(String plain, String key, String mode, String iv) {
        return encrypt("AES", mode, paddingFor(mode), plain, key, iv);
    }

    @Override
    public String aesDecrypt(String cipher, String key, String mode, String iv) {
        return decrypt("AES", mode, paddingFor(mode), cipher, key, iv);
    }

    @Override
    public String sm4EncryptHex(String plainHex, String key, String mode, String iv) {
        return Hex.toHexString(transform(
                true, "SM4", mode, paddingFor(mode), Hex.decode(plainHex), key, iv));
    }

    @Override
    public String sm4DecryptHex(String cipherHex, String key, String mode, String iv) {
        return Hex.toHexString(transform(
                false, "SM4", mode, paddingFor(mode), Hex.decode(cipherHex), key, iv));
    }

    @Override
    public String aesEncryptHex(String plainHex, String key, String mode, String iv) {
        return Hex.toHexString(transform(
                true, "AES", mode, paddingFor(mode), Hex.decode(plainHex), key, iv));
    }

    @Override
    public String aesDecryptHex(String cipherHex, String key, String mode, String iv) {
        return Hex.toHexString(transform(
                false, "AES", mode, paddingFor(mode), Hex.decode(cipherHex), key, iv));
    }

    @Override
    public String desEdeEncrypt(String plain, String key, String mode, String iv) {
        return encrypt("DESede", mode, paddingFor(mode), plain, key, iv);
    }

    @Override
    public String desEdeDecrypt(String cipher, String key, String mode, String iv) {
        return decrypt("DESede", mode, paddingFor(mode), cipher, key, iv);
    }

    @Override
    public String sm3Hash(String text) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SM3", PROVIDER);
            return Hex.toHexString(digest.digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("SM3 摘要失败", e);
        }
    }

    private String encrypt(
            String algorithm, String mode, String padding,
            String plain, String keyHex, String ivHex) {
        return encode(transform(
                true, algorithm, mode, padding,
                plain.getBytes(StandardCharsets.UTF_8), keyHex, ivHex));
    }

    private String decrypt(
            String algorithm, String mode, String padding,
            String cipherText, String keyHex, String ivHex) {
        return new String(
                transform(false, algorithm, mode, padding,
                        decode(cipherText), keyHex, ivHex),
                StandardCharsets.UTF_8);
    }

    /** 原始字节加解密：文本接口按 UTF-8 包装，HEX 接口直接传字节。 */
    private byte[] transform(
            boolean encryptMode, String algorithm, String mode, String padding,
            byte[] input, String keyHex, String ivHex) {
        try {
            Cipher cipher = Cipher.getInstance(transformation(algorithm, mode, padding), PROVIDER);
            cipher.init(encryptMode ? Cipher.ENCRYPT_MODE : Cipher.DECRYPT_MODE,
                    new SecretKeySpec(Hex.decode(keyHex), algorithm),
                    ivSpec(mode, ivHex));
            return cipher.doFinal(input);
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(algorithm + " 加解密失败", e);
        }
    }

    private String transformation(String algorithm, String mode, String padding) {
        return algorithm + "/" + mode + "/" + padding;
    }

    private String paddingFor(String mode) {
        return "GCM".equalsIgnoreCase(mode) || "CFB".equalsIgnoreCase(mode)
                ? "NoPadding" : "PKCS5Padding";
    }

    private AlgorithmParameterSpec ivSpec(String mode, String ivHex) {
        if ("ECB".equalsIgnoreCase(mode)) {
            return null;
        }
        if (ivHex == null || ivHex.isEmpty()) {
            throw new IllegalStateException(mode + " 模式必须提供 IV");
        }
        byte[] iv = Hex.decode(ivHex);
        if ("GCM".equalsIgnoreCase(mode)) {
            return new GCMParameterSpec(128, iv);
        }
        return new IvParameterSpec(iv);
    }

    private String encode(byte[] data) {
        return "BASE64".equals(ciphertextEncoding)
                ? Base64.getEncoder().encodeToString(data) : Hex.toHexString(data);
    }

    private byte[] decode(String text) {
        return "BASE64".equals(ciphertextEncoding)
                ? Base64.getDecoder().decode(text) : Hex.decode(text);
    }

    private ECPublicKeyParameters toPublicKey(String publicKeyHex) {
        ECDomainParameters domain = sm2Domain();
        X9ECParameters x9 = GMNamedCurves.getByName(SM2_CURVE);
        ECPoint point = x9.getCurve().decodePoint(Hex.decode(publicKeyHex));
        return new ECPublicKeyParameters(point, domain);
    }

    private ECPrivateKeyParameters toPrivateKey(String privateKeyHex) {
        return new ECPrivateKeyParameters(new BigInteger(1, Hex.decode(privateKeyHex)), sm2Domain());
    }

    private ECDomainParameters sm2Domain() {
        X9ECParameters x9 = GMNamedCurves.getByName(SM2_CURVE);
        return new ECDomainParameters(x9.getCurve(), x9.getG(), x9.getN(), x9.getH());
    }
}