package ${package};

import ${base_package}.config.ApplicationConstruct;

/** 通用启动类；不绑定 Spring Boot 或具体行内父框架。 */
public final class Application {
    private Application() {
    }

    public static void main(String[] args) {
        new ApplicationConstruct().initialize();
    }
}
