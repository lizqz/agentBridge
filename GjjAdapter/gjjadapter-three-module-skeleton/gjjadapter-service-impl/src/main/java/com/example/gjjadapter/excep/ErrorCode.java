package com.example.gjjadapter.excep;

/** 中性错误分类；接入时可通过统一错误映射替换对外码值。 */
public enum ErrorCode {
    SUCCESS("SUCCESS", "处理成功"),
    INVALID_REQUEST("INVALID_REQUEST", "请求参数不完整"),
    ROUTE_NOT_FOUND("ROUTE_NOT_FOUND", "未找到交易路由"),
    DOWNSTREAM_ERROR("DOWNSTREAM_ERROR", "下游调用失败"),
    SYSTEM_ERROR("SYSTEM_ERROR", "系统处理失败");

    private final String code;
    private final String message;

    ErrorCode(String code, String message) {
        this.code = code;
        this.message = message;
    }

    public String getCode() { return code; }
    public String getMessage() { return message; }
}
