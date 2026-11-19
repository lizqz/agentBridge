package ${package};

import ${base_package}.config.InMemoryRegionProfileRegistry;
import ${base_package}.config.RegionProfile;
import ${base_package}.config.RegionProfileRegistry;
import ${base_package}.socket.SocketConstruct;
import ${base_package}.socket.SocketGatewayServer;
import ${base_package}.utils.JsonMessageCodec;
import ${base_package}.utils.MessageCodec;
import ${base_package}.utils.MessageCodecRegistry;
import ${base_package}.utils.XmlMessageCodec;
import ${base_package}.utils.crypto.GeneratedCryptoBootstrap;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.ApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** Spring Boot 装配：地区档案、报文编解码与 Socket 网关。 */
@Configuration
public class ApplicationConstruct {

    @Bean
    public RegionProfile regionProfile(
            @Value("$${adapter.region-id:default}") String regionId,
            @Value("$${adapter.charset:GBK}") String charset,
            @Value("$${adapter.message-format:XML}") String messageFormat,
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

    @Bean
    public MessageCodec envelopeCodec(RegionProfile profile) {
        MessageCodecRegistry codecs = new MessageCodecRegistry()
                .register(new JsonMessageCodec())
                .register(new XmlMessageCodec());
        return codecs.resolve(profile.getMessageFormat());
    }

    @Bean
    public SocketGatewayServer socketGatewayServer(
            RegionProfile profile,
            RegionProfileRegistry registry,
            MessageCodec envelopeCodec,
            ApplicationContext applicationContext,
            @Value("$${adapter.socket.node-number:}") String nodeNumber) {
        return new SocketConstruct().gateway(
                profile.getRegionId(), registry, envelopeCodec,
                applicationContext, nodeNumber);
    }
}