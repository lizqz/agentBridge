package ${package};

import ${base_package}.config.InMemoryRegionProfileRegistry;
import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
import ${base_package}.utils.crypto.GeneratedCryptoBootstrap;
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
            @Value("$${adapter.downstream.address:}") String downstreamAddress,
            @Value("$${adapter.crypto.peer-public-key:}") String peerPublicKey,
            @Value("$${adapter.crypto.self-private-key:}") String selfPrivateKey,
            @Value("$${adapter.crypto.static-sm4-key:}") String staticSm4Key,
            @Value("$${adapter.crypto.aes-key:}") String aesKey,
            @Value("$${adapter.crypto.des-ede-key:}") String desEdeKey,
            @Value("$${adapter.crypto.iv:}") String cryptoIv,
            @Value("$${adapter.encryption-enabled:false}") boolean encryptionEnabled) {
        RegionProfile profile = new RegionProfile();
        profile.setRegionId(regionId);
        profile.setCharset(charset);
        profile.setMessageFormat(messageFormat);
        profile.setDownstreamAddress(downstreamAddress);
        profile.setEncryptionEnabled(encryptionEnabled);
        profile.setPeerPublicKey(peerPublicKey);
        profile.setSelfPrivateKey(selfPrivateKey);
        profile.setStaticSm4Key(staticSm4Key);
        profile.setAesKey(aesKey);
        profile.setDesEdeKey(desEdeKey);
        profile.setCryptoIv(cryptoIv);
        GeneratedCryptoBootstrap.initialize(profile);
        return profile;
    }

    @Bean
    public RegionProfileRegistry regionProfileRegistry(RegionProfile profile) {
        return new InMemoryRegionProfileRegistry().register(profile);
    }
${socket_config_beans}${crypto_config_beans}}