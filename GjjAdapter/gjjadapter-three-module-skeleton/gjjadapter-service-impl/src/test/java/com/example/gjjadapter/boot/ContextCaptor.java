package com.example.gjjadapter.boot;

import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ApplicationListener;
import org.springframework.context.ConfigurableApplicationContext;

/**
 * 测试辅助监听器：捕获由 {@code Application.main} 启动的应用上下文，
 * 使测试能够在验证启动结果后主动关闭上下文，避免悬空资源影响覆盖率数据落盘。
 *
 * <p>通过 {@code src/test/resources/META-INF/spring.factories} 注册，仅存在于测试类路径。
 */
public final class ContextCaptor implements ApplicationListener<ApplicationReadyEvent> {

    private static volatile ConfigurableApplicationContext capturedContext;

    @Override
    public void onApplicationEvent(ApplicationReadyEvent event) {
        capturedContext = event.getApplicationContext();
    }

    static ConfigurableApplicationContext getCapturedContext() {
        return capturedContext;
    }

    static void reset() {
        capturedContext = null;
    }
}