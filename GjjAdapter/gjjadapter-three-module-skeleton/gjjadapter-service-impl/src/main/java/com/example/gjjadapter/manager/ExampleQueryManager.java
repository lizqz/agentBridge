package com.example.gjjadapter.manager;

import com.example.gjjadapter.config.RegionProfile;
import com.example.gjjadapter.config.RegionProfileRegistry;
import com.example.gjjadapter.constent.Const;
import com.example.gjjadapter.excep.ErrorCode;
import com.example.gjjadapter.in.ExampleQueryRequest;
import com.example.gjjadapter.out.ExampleQueryResponse;
import com.example.gjjadapter.utils.CodeMappingAdapter;
import com.example.gjjadapter.utils.CommonUtil;
import com.example.gjjadapter.utils.ConfiguredCodeMappingAdapter;
import com.example.gjjadapter.utils.ConfiguredFieldMappingAdapter;
import com.example.gjjadapter.utils.FieldMappingAdapter;
import com.example.gjjadapter.utils.FormatAdapter;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * ExampleQuery 编排。字段、码值、格式和下游地址全部来自 RegionProfile。
 * 本样例不调用 db 模块，也不执行持久化。
 */
public class ExampleQueryManager extends AbstractBizManager<
        ExampleQueryRequest, ExampleQueryResponse, ExampleQueryContext> {
    private final RegionProfileRegistry profileRegistry;
    private final DownstreamClient downstreamClient;
    private final FormatAdapter formatAdapter;

    public ExampleQueryManager(
            RegionProfileRegistry profileRegistry,
            DownstreamClient downstreamClient,
            SerialNoGenerator serialNoGenerator,
            FormatAdapter formatAdapter) {
        super(serialNoGenerator);
        this.profileRegistry = profileRegistry;
        this.downstreamClient = downstreamClient;
        this.formatAdapter = formatAdapter;
    }

    @Override
    protected ExampleQueryContext createContext(ExampleQueryRequest request, String serialNo) {
        return new ExampleQueryContext(request, serialNo);
    }

    @Override
    protected void callDownstream(ExampleQueryContext context) {
        RegionProfile profile = profileRegistry.load(context.getRequest().getRegionId());
        Map<String, Object> requestPayload = new LinkedHashMap<>();
        FieldMappingAdapter requestMapper = new ConfiguredFieldMappingAdapter(
                profile.fieldMappings(Const.MAPPING_EXAMPLE_REQUEST));
        requestMapper.map(context.getRequest(), requestPayload);

        adaptCategory(profile, context.getRequest(), requestPayload);
        adaptRequestDate(profile, context.getRequest(), requestPayload);
        putConfigured(requestPayload,
                profile.configuredValue(Const.CONFIG_SERIAL_TARGET_FIELD),
                context.getBusinessSerialNo());

        context.setDownstreamRequest(requestPayload);
        context.setDownstreamResponse(downstreamClient.exchange(
                profile.getDownstreamAddress(), Const.TX_A, requestPayload));
    }

    private void adaptCategory(
            RegionProfile profile,
            ExampleQueryRequest request,
            Map<String, Object> requestPayload) {
        String targetField = profile.configuredValue(Const.CONFIG_CATEGORY_TARGET_FIELD);
        if (!CommonUtil.isBlank(targetField)) {
            CodeMappingAdapter codeMapper = new ConfiguredCodeMappingAdapter(profile);
            requestPayload.put(targetField,
                    codeMapper.map(Const.DIMENSION_CATEGORY, request.getCategoryCode()));
        }
    }

    private void adaptRequestDate(
            RegionProfile profile,
            ExampleQueryRequest request,
            Map<String, Object> requestPayload) {
        String targetField = profile.configuredValue(Const.CONFIG_DATE_TARGET_FIELD);
        String sourcePattern = profile.configuredValue(Const.CONFIG_DATE_SOURCE_PATTERN);
        String targetPattern = profile.configuredValue(Const.CONFIG_DATE_TARGET_PATTERN);
        if (!CommonUtil.isBlank(targetField)
                && !CommonUtil.isBlank(sourcePattern)
                && !CommonUtil.isBlank(targetPattern)) {
            requestPayload.put(targetField, formatAdapter.formatDate(
                    request.getRequestDate(), sourcePattern, targetPattern));
        }
    }

    private void putConfigured(Map<String, Object> target, String field, Object value) {
        if (!CommonUtil.isBlank(field)) {
            target.put(field, value);
        }
    }

    @Override
    public void bizProcessor(ExampleQueryContext context) {
        // TODO(人工业务)
    }

    @Override
    protected ExampleQueryResponse assembleResponse(ExampleQueryContext context) {
        ExampleQueryResponse response = new ExampleQueryResponse();
        RegionProfile profile = profileRegistry.load(context.getRequest().getRegionId());
        FieldMappingAdapter responseMapper = new ConfiguredFieldMappingAdapter(
                profile.fieldMappings(Const.MAPPING_EXAMPLE_RESPONSE));
        responseMapper.map(context.getDownstreamResponse(), response);
        response.setRequestSerialNo(context.getRequest().getRequestSerialNo());
        response.setResponseCode(ErrorCode.SUCCESS.getCode());
        response.setResponseMessage(ErrorCode.SUCCESS.getMessage());
        return response;
    }
}
