package ${package};

import com.czb.hades.common.BootUtils;
import com.ctrip.framework.apollo.spring.annotation.EnableApolloConfig;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.ImportResource;

/** hades 启动类；Apollo 配置与 Dubbo 服务在同一容器启动。 */
@EnableApolloConfig
@ComponentScan(basePackages = "${base_package}")
@SpringBootApplication
@ImportResource("classpath:appCtxProvider-dubbo.xml")
public class Application {

    public static void main(String[] args) {
        SpringApplication.run(Application.class, args);
        BootUtils.hold();
    }
}
