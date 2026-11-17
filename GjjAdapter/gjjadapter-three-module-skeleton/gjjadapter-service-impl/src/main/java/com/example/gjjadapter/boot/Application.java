package com.example.gjjadapter.boot;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * Spring Boot 启动类；扫描 {@code com.example.gjjadapter} 下的配置与入口。
 *
 * <p>config 包中的 {@code ApplicationConstruct} 等手工装配类是容器接入前的
 * 结构占位：接入时将其装配逻辑迁移为 Spring {@code @Configuration}/{@code @Bean}，
 * 或由行内父框架替代。业务交易逻辑不因启动方式变化而修改。
 */
@SpringBootApplication(scanBasePackages = "com.example.gjjadapter")
public class Application {

    public static void main(String[] args) {
        SpringApplication.run(Application.class, args);
    }
}
