package ${package};

import ${base_package}.config.InMemoryRegionProfileRegistry;
import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
import ${base_package}.utils.crypto.GeneratedCryptoBootstrap;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
${socket_config_imports_spring}
/** Spring Boot 装配：地区档案，以及仅当 IR 声明 SOCKET 时才装配的网关。 */
@Configuration
public class ApplicationConstruct {

    @Bean
    public RegionProfile regionProfile(
            @Value("$${adapter.region-id:default}") String regionId,
            @Value("$${adapter.charset:UTF-8}") String charset,
            @Value("$${adapter.message-format:JSON}") String messageFormat,
            @Value("$${adapter.downstream.address:}") String downstreamAddress,
            @Value("$${adapter.encryption-enabled:false}") boolean encryptionEnabled) {
        RegionProfile profile = new RegionProfile();
        profile.setRegionId(regionId);
        profile.setCharset(charset);
        profile.setMessageFormat(messageFormat);
        profile.setDownstreamAddress(downstreamAddress);
        profile.setEncryptionEnabled(encryptionEnabled);
        GeneratedCryptoBootstrap.initialize(profile);
        return profile;
    }

    @Bean
    public RegionProfileRegistry regionProfileRegistry(RegionProfile profile) {
        return new InMemoryRegionProfileRegistry().register(profile);
    }
${socket_config_beans}}