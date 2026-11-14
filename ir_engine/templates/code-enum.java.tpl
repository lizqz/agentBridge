package ${package};

/** IR 码表统一枚举；所有码表共用本类，不再为每个码表单独生成枚举。 */
public enum ${class_name} {
${entries}

    public static final String IR_METADATA = ${metadata};

    private final String dimension;
    private final String code;
    private final String meaning;

    ${class_name}(String dimension, String code, String meaning) {
        this.dimension = dimension;
        this.code = code;
        this.meaning = meaning;
    }

    public String getDimension() {
        return dimension;
    }

    public String getCode() {
        return code;
    }

    public String getMeaning() {
        return meaning;
    }

    public static java.util.List<${class_name}> ofDimension(String dimension) {
        java.util.List<${class_name}> result = new java.util.ArrayList<>();
        for (${class_name} item : values()) {
            if (item.dimension.equals(dimension)) {
                result.add(item);
            }
        }
        return result;
    }

    public static ${class_name} from(String dimension, String code) {
        for (${class_name} item : values()) {
            if (item.dimension.equals(dimension) && item.code.equals(code)) {
                return item;
            }
        }
        return null;
    }
}