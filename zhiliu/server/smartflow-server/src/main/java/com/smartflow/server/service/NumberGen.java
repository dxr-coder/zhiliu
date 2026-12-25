package com.smartflow.server.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.concurrent.atomic.AtomicLong;

/**
 * 单号发号器：Redis INCR 原子自增（跨进程唯一），替代旧 AtomicInteger %100（多实例撞号 + 溢出回绕两个坑）。
 * 数据流向：业务 Service → genNo(prefix) → Redis key "gen:{prefix}:{yyyy-MM-dd}" INCR → 返回 prefix-date-NN
 * 数据形状：L-2026-12-13-07；Redis 不可用时 fail-open 到进程内 AtomicLong（单实例演示可接受）。
 */
@Component
public class NumberGen {

    private static final Logger log = LoggerFactory.getLogger(NumberGen.class);
    private static final DateTimeFormatter D = DateTimeFormatter.ofPattern("yyyy-MM-dd");

    private final StringRedisTemplate redis;
    /** Redis 挂时的降级计数（启动时用库内当日最大序号 seed，保证号段衔接）。 */
    private final AtomicLong fallback = new AtomicLong(0);

    public NumberGen(StringRedisTemplate redis) {
        this.redis = redis;
    }

    /** 启动 seed：库内当日已有最大序号写入 Redis（NX，不覆盖已在增长的计数）。 */
    public void seed(String prefix, int maxToday) {
        String key = key(prefix);
        try {
            Boolean ok = redis.opsForValue().setIfAbsent(key, String.valueOf(maxToday));
            if (Boolean.FALSE.equals(ok)) {
                log.info("[NumberGen] {} Redis 已有计数，跳过 seed({})", key, maxToday);
            }
        } catch (Exception e) {
            log.warn("[NumberGen] seed fail-open: {}", e.getMessage());
        }
        fallback.updateAndGet(cur -> Math.max(cur, maxToday));
    }

    /**
     * 生成当日单号。
     *
     * @param prefix L|E|T|M|P
     * @return 如 T-2026-12-13-07（序号不再 %100 回绕，跨 99 自然增长）
     */
    public String genNo(String prefix) {
        String date = LocalDate.now().format(D);
        long seq;
        try {
            Long n = redis.opsForValue().increment(key(prefix));
            seq = n != null ? n : fallback.incrementAndGet();
        } catch (Exception e) {
            log.warn("[NumberGen] INCR fail-open 到内存计数: {}", e.getMessage());
            seq = fallback.incrementAndGet();
        }
        return prefix + "-" + date + "-" + String.format("%02d", seq);
    }

    private String key(String prefix) {
        return "gen:" + prefix + ":" + LocalDate.now().format(D);
    }
}
