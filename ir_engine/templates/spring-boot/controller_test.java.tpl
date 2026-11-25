package ${package};

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/** 由 IR 通讯决策生成的契约测试；断言路径、媒体类型与 HTTP 状态。 */
@SpringBootTest
@AutoConfigureMockMvc
class ${entry_class}Test {
    @Autowired
    private MockMvc mockMvc;

    @Test
    void contract() throws Exception {
        mockMvc.perform(post(${endpoint_java})
                        .contentType(MediaType.parseMediaType(${content_type_java}))
                        .content("{}"))
                .andExpect(status().isOk());
    }
}