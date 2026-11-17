package ${package};

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * Spring Boot 启动类；扫描 {@code ${base_package}} 下的配置与入口。
 *
 * <p>config 包中的 ApplicationConstruct 等手工装配类是容器接入前的结构占位：
 * 接入时将其装配逻辑迁移为 Spring @Configuration/@Bean。业务交易逻辑不因
 * 启动方式变化而修改。
 */
@SpringBootApplication(scanBasePackages = "${base_package}")
public class Application {

    public static void main(String[] args) {
        SpringApplication.run(Application.class, args);
    }
}
