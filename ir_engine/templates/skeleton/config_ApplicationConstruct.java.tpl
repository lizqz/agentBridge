package ${package};

import ${base_package}.utils.crypto.GeneratedCryptoBootstrap;
${socket_config_imports}
/** 顶层装配入口；装载地区档案，并仅在 IR 声明 SOCKET 时启动监听。 */
public class ApplicationConstruct {
    public void initialize() {
${socket_start_block}
    }
}