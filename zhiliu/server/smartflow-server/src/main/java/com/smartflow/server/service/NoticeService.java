package com.smartflow.server.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.smartflow.pojo.entity.Notice;
import com.smartflow.server.infra.RedisSupport;
import com.smartflow.server.mapper.NoticeMapper;
import org.springframework.stereotype.Service;

import java.time.LocalDateTime;
import java.util.List;

@Service
public class NoticeService {

    /** 未读数缓存 TTL（秒）：写路径（push/readAll）主动失效，读路径 cache-aside。 */
    private static final long UNREAD_TTL = 30;

    private final NoticeMapper noticeMapper;
    private final RedisSupport redisSupport;

    public NoticeService(NoticeMapper noticeMapper, RedisSupport redisSupport) {
        this.noticeMapper = noticeMapper;
        this.redisSupport = redisSupport;
    }

    public void push(Long userId, String type, String title, String body,
                     String bizType, Long bizId) {
        Notice n = new Notice();
        n.setUserId(userId);
        n.setType(type);
        n.setTitle(title);
        n.setBody(body);
        n.setBizType(bizType);
        n.setBizId(bizId);
        n.setReadFlag(false);
        n.setCreatedAt(LocalDateTime.now());
        noticeMapper.insert(n);
        // 实时化：pub/sub 广播给 Python SSE（前端秒级弹通知，不等轮询）
        redisSupport.publish("notify:user:" + userId,
                "{\"type\":\"notice\",\"notice_type\":\"" + type + "\",\"title\":\""
                        + (title == null ? "" : title.replace("\"", "'")) + "\"}");
        // 未读数缓存失效：直接删 key（曾误写成 publish 到无人订阅的频道 = 永不失效）
        redisSupport.delete("notice:unread:" + userId);
    }

    public List<Notice> list(Long userId, Boolean unreadOnly, String type) {
        return noticeMapper.selectList(new LambdaQueryWrapper<Notice>()
                .eq(Notice::getUserId, userId)
                .eq(Boolean.TRUE.equals(unreadOnly), Notice::getReadFlag, false)
                .eq(type != null && !type.isBlank(), Notice::getType, type)
                .orderByDesc(Notice::getPinned)
                .orderByDesc(Notice::getCreatedAt)
                .last("LIMIT 100"));
    }

    public long unreadCount(Long userId) {
        // cache-aside：30s 内直接回缓存；push/readAll 时发失效广播（本实例也可直接删）
        String key = "notice:unread:" + userId;
        try {
            String cached = redisSupport.get(key);
            if (cached != null) {
                return Long.parseLong(cached);
            }
        } catch (Exception ignore) {
            // fail-open：Redis 挂了直接查 DB
        }
        Long c = noticeMapper.selectCount(new LambdaQueryWrapper<Notice>()
                .eq(Notice::getUserId, userId)
                .eq(Notice::getReadFlag, false));
        long count = c == null ? 0 : c;
        redisSupport.setex(key, UNREAD_TTL, String.valueOf(count));
        return count;
    }

    /** 单条已读（幂等）。 */
    public void readOne(Long userId, Long noticeId) {
        Notice upd = new Notice();
        upd.setReadFlag(true);
        noticeMapper.update(upd, new LambdaQueryWrapper<Notice>()
                .eq(Notice::getId, noticeId)
                .eq(Notice::getUserId, userId));
        redisSupport.delete("notice:unread:" + userId);
    }

    /** 置顶/取消置顶（admin）。 */
    public void pin(Long noticeId, boolean pinned) {
        Notice upd = new Notice();
        upd.setPinned(pinned ? 1 : 0);
        noticeMapper.updateById(upd);
    }

    /** 发布公告（perm: notice:publish 由 Controller 校验）。 */
    public Notice publish(Long userId, String title, String body, boolean pinned) {
        if (title == null || title.isBlank()) {
            throw new com.smartflow.common.BusinessException(400, "公告标题必填");
        }
        Notice n = new Notice();
        n.setUserId(userId);
        n.setType("announcement");
        n.setTitle(title);
        n.setBody(body);
        n.setReadFlag(false);
        n.setPinned(pinned ? 1 : 0);
        n.setCreatedAt(LocalDateTime.now());
        noticeMapper.insert(n);
        return n;
    }

    public void readAll(Long userId) {
        Notice upd = new Notice();
        upd.setReadFlag(true);
        noticeMapper.update(upd, new LambdaQueryWrapper<Notice>()
                .eq(Notice::getUserId, userId)
                .eq(Notice::getReadFlag, false));
        redisSupport.delete("notice:unread:" + userId);
    }
}
