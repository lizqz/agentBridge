package ${package};

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.Security;
import javax.crypto.Cipher;
import javax.crypto.spec.SecretKeySpec;
import org.bouncycastle.jce.provider.BouncyCastleProvider;
import org.bouncycastle.util.encoders.Hex;

/** SM4/ECB/PKCS5（BouncyCastle）加解密工具类；密钥由部署配置注入，代码中不保存密钥。 */
public final class Sm4EcbCodec {
    private static final String PROVIDER = "BC";
    private static final String TRANSFORMATION = "SM4/ECB/PKCS5Padding";

    static {
        if (Security.getProvider(PROVIDER) == null) {
            Security.addProvider(new BouncyCastleProvider());
        }
    }

    private Sm4EcbCodec() {
    }

    public static String encryptHex(String plain, String keyHex) {
        try {
            Cipher cipher = Cipher.getInstance(TRANSFORMATION, PROVIDER);
            cipher.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(Hex.decode(keyHex), "SM4"));
            return Hex.toHexString(cipher.doFinal(plain.getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("SM4 加密失败", e);
        }
    }

    public static String decryptStr(String cipherHex, String keyHex) {
        try {
            Cipher cipher = Cipher.getInstance(TRANSFORMATION, PROVIDER);
            cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(Hex.decode(keyHex), "SM4"));
            return new String(cipher.doFinal(Hex.decode(cipherHex)), StandardCharsets.UTF_8);
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("SM4 解密失败", e);
        }
    }
}