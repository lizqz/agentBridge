package com.example.gjjadapter.config;

import com.example.gjjadapter.controller.ExampleQueryController;
import com.example.gjjadapter.filter.TraceRequestFilter;
import com.example.gjjadapter.impl.ExampleQueryInteractImpl;
import com.example.gjjadapter.manager.DownstreamClient;
import com.example.gjjadapter.manager.ExampleQueryManager;
import com.example.gjjadapter.manager.LocalSerialNoGenerator;
import com.example.gjjadapter.utils.JsonMessageCodec;
import com.example.gjjadapter.utils.MessageCodecRegistry;
import com.example.gjjadapter.utils.XmlMessageCodec;
import com.example.gjjadapter.utils.crypto.CryptoConfig;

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
