package ${package};

import ${base_package}.controller.ExampleQueryController;
import ${base_package}.filter.TraceRequestFilter;
import ${base_package}.impl.ExampleQueryInteractImpl;
import ${base_package}.manager.DownstreamClient;
import ${base_package}.manager.ExampleQueryManager;
import ${base_package}.manager.LocalSerialNoGenerator;
import ${base_package}.utils.JsonMessageCodec;
import ${base_package}.utils.MessageCodecRegistry;
import ${base_package}.utils.XmlMessageCodec;
import ${base_package}.utils.crypto.CryptoConfig;

/** 顶层装配入口；生产工程可由 Spring/行内框架替代本类。 */
public class ApplicationConstruct {
    public ExampleQueryController exampleQueryController(
            RegionProfileRegistry profileRegistry,
            DownstreamClient downstreamClient,
            CryptoConfig cryptoConfig) {
        MessageCodecRegistry codecs = new MessageCodecRegistry()
                .register(new JsonMessageCodec())
                .register(new XmlMessageCodec());
        FilterConfig filters = new FilterConfig().add(new TraceRequestFilter());
        BusinessConstruct business = new BusinessConstruct();
        ExampleQueryManager manager = business.exampleQueryManager(
                profileRegistry, downstreamClient, new LocalSerialNoGenerator());
        ExampleQueryInteractImpl interact = business.exampleQueryInteract(manager);
        return business.exampleQueryController(profileRegistry, cryptoConfig, codecs,
                manager, interact, filters);
    }

    public void initialize() {
        // TODO(接入): 从配置中心装载 RegionProfile 并交由行内容器启动各入口。
    }
}
