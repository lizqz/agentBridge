package ${package};

import cn.hutool.core.util.HexUtil;
import cn.hutool.crypto.Mode;
import cn.hutool.crypto.Padding;
import cn.hutool.crypto.symmetric.SM4;
import java.nio.charset.StandardCharsets;

/** SM4/ECB/HEX 加解密工具类；密钥由部署配置注入，代码中不保存密钥。 */
public final class Sm4EcbCodec {
    private Sm4EcbCodec() {
    }

    public static String encryptHex(String plain, String keyHex) {
        return new SM4(Mode.ECB, Padding.PKCS5Padding, HexUtil.decodeHex(keyHex))
                .encryptHex(plain.getBytes(StandardCharsets.UTF_8));
    }

    public static String decryptStr(String cipherHex, String keyHex) {
        return new SM4(Mode.ECB, Padding.PKCS5Padding, HexUtil.decodeHex(keyHex))
                .decryptStr(cipherHex, StandardCharsets.UTF_8);
    }
}