package ${package};

import ${base_package}.controller.ExampleQueryController;
import ${base_package}.controller.MethodLevelRouter;
import ${base_package}.impl.ExampleQueryInteractImpl;
import ${base_package}.manager.DownstreamClient;
import ${base_package}.manager.ExampleQueryManager;
import ${base_package}.manager.SerialNoGenerator;
import ${base_package}.utils.DefaultFormatAdapter;
import ${base_package}.utils.MessageCodecRegistry;
import ${base_package}.utils.crypto.CryptoConfig;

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
        return new ExampleQueryController(profileRegistry, cryptoConfig, codecRegistry,
                new MethodLevelRouter(interact), manager, filterConfig);
    }
}
