package com.example.adapter.zjsz004;

import com.example.adapter.adaptation.CodeMappingAdapter;
import com.example.adapter.adaptation.ConfiguredCodeMappingAdapter;
import com.example.adapter.adaptation.ConfiguredFieldMappingAdapter;
import com.example.adapter.adaptation.DefaultFormatAdapter;
import com.example.adapter.adaptation.FieldMappingAdapter;
import com.example.adapter.adaptation.FormatAdapter;
import com.example.adapter.adaptation.MessageCodec;
import com.example.adapter.business.AbstractBizManager;
import com.example.adapter.business.BizProcessor;
import com.example.adapter.config.RegionProfile;
import com.example.adapter.downstream.DownstreamClient;
import com.example.adapter.orchestration.TransactionContext;
import java.math.BigDecimal;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** ZJSZ004 接收冲还结果反馈 manager。 */
public class Zjsz004Manager extends AbstractBizManager<
        Zjsz004Request, Zjsz004Response, TransactionContext<Zjsz004Request, Zjsz004Response>> {
    private static final String TX_CODE = "ZJSZ004";

    private final RegionProfile profile;
    private final FieldMappingAdapter requestMapping;
    private final FieldMappingAdapter responseHeaderMapping;
    private final FieldMappingAdapter responseDataMapping;
    private final CodeMappingAdapter codeMapping;
    private final FormatAdapter formatAdapter;
    private final MessageCodec codec;
    private final DownstreamClient downstream;

    public Zjsz004Manager(RegionProfile profile, MessageCodec codec, DownstreamClient downstream) {
        this.profile = profile;
        this.codec = codec;
        this.downstream = downstream;
        this.requestMapping = new ConfiguredFieldMappingAdapter(
                profile.fieldMappings(TX_CODE + ".request.downstream"));
        this.responseHeaderMapping = new ConfiguredFieldMappingAdapter(
                profile.fieldMappings(TX_CODE + ".response.header"));
        this.responseDataMapping = new ConfiguredFieldMappingAdapter(
                profile.fieldMappings(TX_CODE + ".response.downstream"));
        this.codeMapping = new ConfiguredCodeMappingAdapter(profile);
        this.formatAdapter = new DefaultFormatAdapter();
    }

    @Override
    protected TransactionContext<Zjsz004Request, Zjsz004Response> newContext(
            Zjsz004Request request, String serialNo) {
        TransactionContext<Zjsz004Request, Zjsz004Response> context = new TransactionContext<>();
        context.setRequest(request);
        context.setSerialNo(serialNo);
        return context;
    }

    @Override
    protected void callDownstream(TransactionContext<Zjsz004Request, Zjsz004Response> context) {
        Map<String, Object> request = new LinkedHashMap<>();
        requestMapping.map(context.getRequest(), request);
        mapCode(request, "ZXBH", "fundCenter");
        mapCode(request, "YHBH", "bank");
        mapCode(request, "ZJLX", "certificateType");
        mapCode(request, "CHJG", "repaymentResult");
        formatDate(request, "FSRQ");
        formatDate(request, "FSSJ");
        formatAmount(request, "CHZE");
        String downstreamRequest = codec.encode(request);
        context.setDownstreamRequest(downstreamRequest);
        context.setDownstreamData(decodeDownstream(downstream.call(downstreamRequest)));
    }

    @Override
    protected BizProcessor<TransactionContext<Zjsz004Request, Zjsz004Response>> bizProcessor() {
        return context -> {
            // TODO(人工业务)
        };
    }

    @Override
    protected Zjsz004Response assembleResponse(
            TransactionContext<Zjsz004Request, Zjsz004Response> context) {
        Zjsz004Response response = new Zjsz004Response();
        responseHeaderMapping.map(context.getRequest(), response);
        responseDataMapping.map(context.getDownstreamData(), response);
        if (response.getJYJG() != null) {
            response.setJYJG(codeMapping.map("transactionResult", response.getJYJG()));
        }
        context.setResponse(response);
        return response;
    }

    @Override
    protected String nextSerialNo() {
        return profile.nextSerialNo();
    }

    private void mapCode(Map<String, Object> values, String field, String dimension) {
        Object value = values.get(field);
        if (value != null && !String.valueOf(value).trim().isEmpty()) {
            values.put(field, codeMapping.map(dimension, String.valueOf(value)));
        }
    }

    private void formatDate(Map<String, Object> values, String field) {
        Object value = values.get(field);
        if (value != null && !String.valueOf(value).trim().isEmpty()) {
            values.put(field, formatAdapter.formatDate(
                    String.valueOf(value),
                    profile.formatRule(field + ".source"),
                    profile.formatRule(field + ".target")));
        }
    }

    private void formatAmount(Map<String, Object> values, String field) {
        Object value = values.get(field);
        if (value != null) {
            values.put(field, new BigDecimal(formatAdapter.formatAmount(
                    String.valueOf(value),
                    profile.formatRule("amount.sourceUnit"),
                    profile.formatRule("amount.targetUnit"))));
        }
    }

    private Object decodeDownstream(Object value) {
        if (value == null) {
            return Collections.emptyMap();
        }
        return value instanceof String ? codec.decode((String) value, Map.class) : value;
    }
}
