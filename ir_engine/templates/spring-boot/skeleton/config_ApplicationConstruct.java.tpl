package ${package};

import ${base_package}.config.InMemoryRegionProfileRegistry;
import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
${crypto_bootstrap_import}
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
${socket_config_imports_spring}${crypto_config_imports_spring}
/** Spring Boot 装配：地区档案；按需装配 SOCKET 网关与加解密组件。 */
@Configuration
public class ApplicationConstruct {

    @Bean
    public RegionProfile regionProfile(
            @Value("$${adapter.region-id:default}") String regionId,
            @Value("$${adapter.charset:UTF-8}") String charset,
            @Value("$${adapter.message-format:JSON}") String messageFormat,
            @Value("$${adapter.downstream.address:}") String downstreamAddress${crypto_config_params}) {
        RegionProfile profile = new RegionProfile();
        profile.setRegionId(regionId);
        profile.setCharset(charset);
        profile.setMessageFormat(messageFormat);
        profile.setDownstreamAddress(downstreamAddress);
${crypto_profile_setters}
${crypto_bootstrap_initialize}
        return profile;
    }

    @Bean
    public RegionProfileRegistry regionProfileRegistry(RegionProfile profile) {
        return new InMemoryRegionProfileRegistry().register(profile);
    }
${socket_config_beans}${crypto_config_beans}}