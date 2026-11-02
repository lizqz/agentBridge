package com.example.gjjadapter.config;

import com.example.gjjadapter.controller.ExampleQueryController;
import com.example.gjjadapter.controller.MethodLevelRouter;
import com.example.gjjadapter.impl.ExampleQueryInteractImpl;
import com.example.gjjadapter.manager.DownstreamClient;
import com.example.gjjadapter.manager.ExampleQueryManager;
import com.example.gjjadapter.manager.SerialNoGenerator;
import com.example.gjjadapter.utils.DefaultFormatAdapter;
import com.example.gjjadapter.utils.MessageCodecRegistry;
import com.example.gjjadapter.utils.crypto.CryptoConfig;

/** ExampleQuery 的 manager、Interact 和 controller 装配。 */
public class BusinessConstruct {
    public ExampleQueryManager exampleQueryManager(
            RegionProfileRegistry profileRegistry,
            DownstreamClient downstreamClient,
            SerialNoGenerator serialNoGenerator) {
        return new ExampleQueryManager(profileRegistry, downstreamClient,
                serialNoGenerator, new DefaultFormatAdapter());
    }

    public ExampleQueryInteractImpl exampleQueryInteract(ExampleQueryManager manager) {
        return new ExampleQueryInteractImpl(manager);
    }

    public ExampleQueryController exampleQueryController(
            RegionProfileRegistry profileRegistry,
            CryptoConfig cryptoConfig,
            MessageCodecRegistry codecRegistry,
            ExampleQueryManager manager,
            ExampleQueryInteractImpl interact,
            FilterConfig filterConfig) {
        return new ExampleQueryController(profileRegistry, cryptoConfig, codecRegistry,\
                new MethodLevelRouter(interact), manager, filterConfig);
    }
}
