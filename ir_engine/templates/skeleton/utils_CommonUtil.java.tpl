package ${package};

/** 无业务含义的通用工具。 */
public final class CommonUtil {
    private CommonUtil() {
    }

    public static boolean isBlank(String value) {
        return value == null || value.trim().isEmpty();
    }

    /** 定长字段右侧补空格；超长时原样返回，由校验注解负责拒绝。 */
    public static String padRight(String value, int length) {
        if (value == null || value.length() >= length) {
            return value;
        }
        StringBuilder builder = new StringBuilder(value);
        while (builder.length() < length) {
            builder.append(' ');
        }
        return builder.toString();
    }

    /** 定长字段左侧补零；超长时原样返回，由校验注解负责拒绝。 */
    public static String padLeft(String value, int length) {
        if (value == null || value.length() >= length) {
            return value;
        }
        StringBuilder builder = new StringBuilder();
        while (builder.length() + value.length() < length) {
            builder.append('0');
        }
        return builder.append(value).toString();
    }
}
