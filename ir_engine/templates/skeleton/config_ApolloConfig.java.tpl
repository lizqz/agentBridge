package ${package};

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Configuration;

/**
 * 适配器运行期配置的集中入口。
 *
 * <p>所有 adapter.* 配置项在此统一声明键与默认值；部署时由 Apollo（hades
 * 框架自带配置内容）按同名键覆盖。装配类与业务组件只注入本类，不再各自
 * 散写 {@code @Value}。默认值即文档约定，未接入配置中心时行为不变。
 */
@Configuration
public class ApolloConfig {
${apollo_config_fields}

${apollo_config_getters}
}
