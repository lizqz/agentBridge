package ${package};

import java.time.Instant;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import org.springframework.stereotype.Component;

/** 内存 Token 存储；生产环境可替换为 Redis，不影响 TokenService 契约。 */
@Component
public class InMemoryTokenStore {
    private final Map<String, Instant> expirations = new ConcurrentHashMap<>();

    public void put(String token, long ttlSeconds) {
        expirations.put(token, Instant.now().plusSeconds(ttlSeconds));
    }

    public boolean isValid(String token) {
        Instant expiresAt = expirations.get(token);
        return expiresAt != null && expiresAt.isAfter(Instant.now());
    }
}