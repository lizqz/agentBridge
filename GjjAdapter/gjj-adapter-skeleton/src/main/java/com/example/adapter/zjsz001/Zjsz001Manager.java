package com.example.adapter.zjsz001;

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

/** ZJSZ001 业务办理前查询 manager。 */
public class Zjsz001Manager extends AbstractBizManager<
        Zjsz001Request, Zjsz001Response, TransactionContext<Zjsz001Request, Zjsz001Response>> {
    private static final String TX_CODE = "ZJSZ001";

    private final RegionProfile profile;
    private final FieldMappingAdapter requestMapping;
    private final FieldMappingAdapter responseHeaderMapping;
    private final FieldMappingAdapter responseDataMapping;
    private final CodeMappingAdapter codeMapping;
    private final FormatAdapter formatAdapter;
    private final MessageCodec codec;
    private final DownstreamClient downstream;

    public Zjsz001Manager(RegionProfile profile, MessageCodec codec, DownstreamClient downstream) {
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
    protected TransactionContext<Zjsz001Request, Zjsz001Response> newContext(
            Zjsz001Request request, String serialNo) {
        TransactionContext<Zjsz001Request, Zjsz001Response> context = new TransactionContext<>();
        context.setRequest(request);
        context.setSerialNo(serialNo);
        return context;
    }

    @Override
    protected void callDownstream(TransactionContext<Zjsz001Request, Zjsz001Response> context) {
        Map<String, Object> request = new LinkedHashMap<>();
        requestMapping.map(context.getRequest(), request);
        mapCode(request, "ZXBH", "fundCenter");
        mapCode(request, "YHBH", "bank");
        mapCode(request, "ZJLX", "certificateType");
        mapCode(request, "JKRZJLX", "certificateType");
        mapCode(request, "YZJKRGX", "borrowerRelationship");
        mapCode(request, "DKZT", "loanStatus");
        mapCode(request, "DKD", "administrativeDivision");
        mapCode(request, "DKLX", "loanType");
        formatDate(request, "FSRQ");
        formatDate(request, "FSSJ");
        formatDate(request, "JKFFR");
        formatAmount(request, "FWZJ");
        formatAmount(request, "JKFFE");
        formatAmount(request, "DKYE");
        String downstreamRequest = codec.encode(request);
        context.setDownstreamRequest(downstreamRequest);
        context.setDownstreamData(decodeDownstream(downstream.call(downstreamRequest)));
    }

    @Override
    protected BizProcessor<TransactionContext<Zjsz001Request, Zjsz001Response>> bizProcessor() {
        return context -> {
            // TODO(人工业务)
        };
    }

    @Override
    protected Zjsz001Response assembleResponse(
            TransactionContext<Zjsz001Request, Zjsz001Response> context) {
        Zjsz001Response response = new Zjsz001Response();
        responseHeaderMapping.map(context.getRequest(), response);
        responseDataMapping.map(context.getDownstreamData(), response);
        if (response.getJYJG() != null) {
            response.setJYJG(codeMapping.map("transactionResult", response.getJYJG()));
        }
        if (response.getKCHJE() != null) {
            response.setKCHJE(new BigDecimal(formatAdapter.formatAmount(
                    response.getKCHJE().toPlainString(),
                    profile.formatRule("amount.targetUnit"),
                    profile.formatRule("amount.sourceUnit"))));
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
