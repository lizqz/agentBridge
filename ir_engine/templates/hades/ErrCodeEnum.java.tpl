package ${package};

/** 交易结果码；业务异常码由接入方在接入阶段按行内规范补齐。 */
public final class ErrCodeEnum {

    private ErrCodeEnum() {
    }

    public enum ErrCode {
        SUCCESS("000000", "交易成功"),
        FAIL("999999", "交易失败");

        private final String code;
        private final String msg;

        ErrCode(String code, String msg) {
            this.code = code;
            this.msg = msg;
        }

        public String getCode() {
            return code;
        }

        public String getMsg() {
            return msg;
        }
    }
}
