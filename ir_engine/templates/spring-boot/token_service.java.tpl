package ${package};

import ${base_package}.config.ApolloConfig;
import ${base_package}.excep.BusinessException;
import ${base_package}.excep.ErrorCode;
import java.util.UUID;
import org.springframework.stereotype.Service;

/** Token 发放与校验；有效期取自 ApolloConfig，不写死文档时长。 */
@Service
public class TokenService {
    private final InMemoryTokenStore store;
    private final long ttlSeconds;

    public TokenService(InMemoryTokenStore store, ApolloConfig config) {
        this.store = store;
        this.ttlSeconds = config.getTokenTtlSeconds();
    }

    public String issue(String subject) {
        String token = UUID.randomUUID().toString().replace("-", "");
        store.put(token, ttlSeconds);
        return token;
    }

    public void verify(String token) {
        if (token == null || !store.isValid(token)) {
            throw new BusinessException(ErrorCode.INVALID_REQUEST, "token 无效或已过期");
        }
    }
}