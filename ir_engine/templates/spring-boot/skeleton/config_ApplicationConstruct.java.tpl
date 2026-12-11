package ${package};

import ${base_package}.config.InMemoryRegionProfileRegistry;
import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
${crypto_bootstrap_import}
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
${socket_config_imports_spring}${crypto_config_imports_spring}
/** Spring Boot 装配：地区档案；按需装配 SOCKET 网关与加解密组件。配置项统一取自 ApolloConfig。 */
@Configuration
public class ApplicationConstruct {

    @Bean
    public RegionProfile regionProfile(ApolloConfig config) {
        RegionProfile profile = new RegionProfile();
        profile.setRegionId(config.getRegionId());
        profile.setCharset(config.getCharset());
        profile.setMessageFormat(config.getMessageFormat());
        profile.setDownstreamAddress(config.getDownstreamAddress());
${crypto_profile_setters}
${crypto_bootstrap_initialize}
        return profile;
    }

    @Bean
    public RegionProfileRegistry regionProfileRegistry(RegionProfile profile) {
        return new InMemoryRegionProfileRegistry().register(profile);
    }
${socket_config_beans}${crypto_config_beans}}
