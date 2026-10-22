package com.example.gjjadapter.api;

import com.example.gjjadapter.in.ExampleQueryRequest;
import com.example.gjjadapter.out.ExampleQueryResponse;

/** 交易服务契约；后续每增加一笔交易，在此增加一个强类型方法。 */
public interface InteractApi {
    ExampleQueryResponse exampleQuery(ExampleQueryRequest request);
}
