package ${package};

/**
 * IR-CODE-SET: ${code_set_id}
 * ${description}
 */
public enum ${class_name} {
${entries}

    public static final String IR_METADATA = ${code_table_json};

    private final String code;
    private final String meaning;

    ${class_name}(String code, String meaning) {
        this.code = code;
        this.meaning = meaning;
    }

    public String getCode() {
        return code;
    }

    public String getMeaning() {
        return meaning;
    }
}
