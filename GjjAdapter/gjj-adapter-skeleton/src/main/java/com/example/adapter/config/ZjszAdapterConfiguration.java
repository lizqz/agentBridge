package com.example.adapter.config;

import com.example.adapter.adaptation.MessageCodec;
import com.example.adapter.adaptation.SimpleJsonMessageCodec;
import com.example.adapter.crypto.CryptoConfig;
import com.example.adapter.crypto.CryptoPrimitives;
import com.example.adapter.downstream.MockBackend;
import com.example.adapter.entry.ConfiguredTransactionRouter;
import com.example.adapter.entry.ZjszGatewayController;
import com.example.adapter.zjsz001.Zjsz001InteractImpl;
import com.example.adapter.zjsz001.Zjsz001Manager;
import com.example.adapter.zjsz001.Zjsz001Request;
import com.example.adapter.zjsz002.Zjsz002InteractImpl;
import com.example.adapter.zjsz002.Zjsz002Manager;
import com.example.adapter.zjsz002.Zjsz002Request;
import com.example.adapter.zjsz003.Zjsz003InteractImpl;
import com.example.adapter.zjsz003.Zjsz003Manager;
import com.example.adapter.zjsz003.Zjsz003Request;
import com.example.adapter.zjsz004.Zjsz004InteractImpl;
import com.example.adapter.zjsz004.Zjsz004Manager;
import com.example.adapter.zjsz004.Zjsz004Request;
import java.util.Collections;
import java.util.Map;

/** 无框架依赖的装配入口；生产工程可等价替换为依赖注入配置。 */
public final class ZjszAdapterConfiguration {
    private ZjszAdapterConfiguration() {
    }

    public static ZjszGatewayController create(
            RegionProfile profile,
            CryptoPrimitives primitives,
            Map<String, Object> mockResponses) {
        MessageCodec codec = new SimpleJsonMessageCodec();
        Map<String, Object> responses = mockResponses == null
                ? Collections.<String, Object>emptyMap() : mockResponses;

        String failureCode = profile.configuredValue("transaction.failureCode");
        Zjsz001InteractImpl interact001 = new Zjsz001InteractImpl(
                new Zjsz001Manager(profile, codec, mock("ZJSZ001", responses, codec)), failureCode);
        Zjsz002InteractImpl interact002 = new Zjsz002InteractImpl(
                new Zjsz002Manager(profile, codec, mock("ZJSZ002", responses, codec)), failureCode);
        Zjsz003InteractImpl interact003 = new Zjsz003InteractImpl(
                new Zjsz003Manager(profile, codec, mock("ZJSZ003", responses, codec)), failureCode);
        Zjsz004InteractImpl interact004 = new Zjsz004InteractImpl(
                new Zjsz004Manager(profile, codec, mock("ZJSZ004", responses, codec)), failureCode);

        ConfiguredTransactionRouter router = new ConfiguredTransactionRouter()
                .register("ZJSZ001", Zjsz001Request.class, interact001::handle)
                .register("ZJSZ002", Zjsz002Request.class, interact002::handle)
                .register("ZJSZ003", Zjsz003Request.class, interact003::handle)
                .register("ZJSZ004", Zjsz004Request.class, interact004::handle);
        return new ZjszGatewayController(
                profile,
                new CryptoConfig(profile.isEncryptionEnabled(), primitives),
                codec,
                router);
    }

    private static MockBackend mock(
            String txCode, Map<String, Object> responses, MessageCodec codec) {
        return new MockBackend(request -> {
            Object response = responses.get(txCode);
            if (response == null) {
                response = Collections.emptyMap();
            }
            return response instanceof String ? response : codec.encode(response);
        });
    }
}
