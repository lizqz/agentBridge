package com.example.gjjadapter.config;

import com.example.gjjadapter.filter.RequestFilter;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/** HTTP/Socket 共用的过滤器装配配置。 */
public class FilterConfig {
    private final List<RequestFilter> filters = new ArrayList<>();

    public FilterConfig add(RequestFilter filter) {
        if (filter != null) {
            filters.add(filter);
        }
        return this;
    }

    public List<RequestFilter> filters() {
        return Collections.unmodifiableList(filters);
    }
}
