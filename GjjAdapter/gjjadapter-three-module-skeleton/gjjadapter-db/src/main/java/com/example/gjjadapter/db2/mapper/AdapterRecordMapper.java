package com.example.gjjadapter.db2.mapper;

import com.example.gjjadapter.db2.model.AdapterRecord;

/**
 * MyBatis Mapper 占位。
 * ExampleQuery 默认不调用本接口；确认有持久化要求后再填写 SQL 和表字段。
 */
public interface AdapterRecordMapper {
    int insert(AdapterRecord record);
    AdapterRecord findById(Long id);
}
