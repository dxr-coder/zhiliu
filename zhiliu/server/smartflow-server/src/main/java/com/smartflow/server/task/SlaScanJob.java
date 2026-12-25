package com.smartflow.server.task;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.smartflow.pojo.entity.SlaEvent;
import com.smartflow.pojo.entity.Ticket;
import com.smartflow.pojo.entity.TicketEvent;
import com.smartflow.server.interceptor.AuthInterceptor.LoginUser;
import com.smartflow.server.mapper.SlaEventMapper;
import com.smartflow.server.mapper.TicketEventMapper;
import com.smartflow.server.mapper.TicketMapper;
import com.smartflow.server.service.AuditService;
import com.smartflow.server.service.NoticeService;
import com.smartflow.server.service.OncallService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDateTime;
import java.util.List;
import com.smartflow.server.infra.RedisSupport;

@Service
@ConditionalOnProperty(name = "smartflow.sla.scan-enabled", havingValue = "true",
        matchIfMissing = true) // 测试/运维可关：smartflow.sla.scan-enabled=false
public class SlaScanJob {

    private static final Logger log = LoggerFactory.getLogger(SlaScanJob.class);

    private final TicketMapper ticketMapper;
    private final TicketEventMapper eventMapper;
    private final SlaEventMapper slaEventMapper;
    private final NoticeService noticeService;
    private final AuditService auditService;
    private final RedisSupport redisSupport;
    private final OncallService oncallService;
    private final TransactionTemplate txTemplate;


    public SlaScanJob(TicketMapper ticketMapper,
                      TicketEventMapper eventMapper,
                      SlaEventMapper slaEventMapper,
                      NoticeService noticeService,
                      AuditService auditService,
                      RedisSupport redisSupport,
                      OncallService oncallService,
                      TransactionTemplate txTemplate) {
        this.redisSupport = redisSupport;
        this.ticketMapper = ticketMapper;
        this.eventMapper = eventMapper;
        this.slaEventMapper = slaEventMapper;
        this.noticeService = noticeService;
        this.auditService = auditService;
        this.oncallService = oncallService;
        this.txTemplate = txTemplate;
    }

    /**
     * 每分钟扫一次；生产可改 cron。
     * 分布式锁 lock:sla:scan（TTL 55s < 周期 60s）：多实例只让一个扫，锁不主动释放、靠过期自然让位。
     */
    @Scheduled(fixedDelayString = "60000")
    public void scan() {
        String token = redisSupport.tryLock("lock:sla:scan", 55_000);
        if (token == null) {
            return; // 另一实例正在扫
        }
        try {
            doScan();
        } catch (Exception e) {
            log.error("[sla] scan failed", e);
        }
        // 不 unlock：TTL 到期自动让位，避免同分钟内二次扫描
    }

    /** 显式事务：原 doScan 的 @Transactional 因 scan() 自调用（Spring 代理）从不生效，
     *  改用 TransactionTemplate 包裹整批扫描写库。 */
    public int doScan() {
        Integer r = txTemplate.execute(status -> doScanTx());
        return r == null ? 0 : r;
    }

    private int doScanTx() {
        LocalDateTime now = LocalDateTime.now();
        // 未关闭且有 deadline 的在途单
        List<Ticket> open = ticketMapper.selectList(new LambdaQueryWrapper<Ticket>()
                .in(Ticket::getStatus, "triage", "assigned", "in_progress",
                        "waiting_user", "waiting_third", "escalated")
                .isNotNull(Ticket::getSlaDeadline));
        int hit = 0;
        for (Ticket t : open) {
            LocalDateTime dl = t.getSlaDeadline();
            if (dl == null) {
                continue;
            }
            boolean breached = isBreached(dl, now);
            boolean remind = shouldRemind(dl, now);

            boolean hasBreach = hasEvent(t.getId(), "breach");
            boolean hasRemind = hasEvent(t.getId(), "remind");

            if (breached && !hasBreach) {
                writeEvent(t.getId(), "breach", null);
                String fromStatus = t.getStatus(); // setStatus 前捕获，审计 from 不能用 fromStatusOf(t)
                if (!"escalated".equals(t.getStatus())) {
                    String from = t.getStatus();
                    t.setStatus("escalated");
                    ticketMapper.updateById(t);
                    TicketEvent ev = new TicketEvent();
                    ev.setTicketId(t.getId());
                    ev.setFromStatus(from);
                    ev.setToStatus("escalated");
                    ev.setActorId(null);
                    ev.setReason("SLA breach auto escalate");
                    ev.setCreatedAt(now);
                    eventMapper.insert(ev);
                }
                noticeService.push(t.getReporterId(), "sla_breach",
                        "SLA 破线 " + t.getTicketNo(), t.getTitle(), "ticket", t.getId());
                if (t.getAssigneeId() != null) {
                    noticeService.push(t.getAssigneeId(), "sla_breach",
                            "你负责的工单 SLA 破线 " + t.getTicketNo(), t.getTitle(), "ticket", t.getId());
                }
                auditService.record(null, "ticket.sla_breach", "ticket", t.getTicketNo(),
                        fromStatus, "escalated", null, null);
                // SLA 升级最后一米：通知当日值班人（oncall 排班路由）
                Long duty = oncallService.onDutyUserId(java.time.LocalDate.now());
                if (duty != null) {
                    noticeService.push(duty, "sla_breach",
                            "值班提醒：SLA 破线 " + t.getTicketNo(), t.getTitle(), "ticket", t.getId());
                }
                redisSupport.publishEventAfterCommit("stream:ticket_events", java.util.Map.of(
                        "type", "sla_breach", "ticket_no", t.getTicketNo(),
                        "title", t.getTitle() == null ? "" : t.getTitle(),
                        "status", "escalated", "priority", t.getPriority() == null ? "" : t.getPriority(),
                        "actor", "system", "at", now.toString()));
                hit++;
            } else if (remind && !hasRemind && !breached) {
                writeEvent(t.getId(), "remind", t.getAssigneeId());
                noticeService.push(t.getAssigneeId() != null ? t.getAssigneeId() : t.getReporterId(),
                        "sla_breach", "SLA 临期 " + t.getTicketNo(), t.getTitle(), "ticket", t.getId());
                hit++;
            }
        }
        if (hit > 0) {
            log.info("[sla] scan hit {}", hit);
        }
        return hit;
    }

    /** 纯判定：deadline 已过 = 破线（可单测）。 */
    static boolean isBreached(java.time.LocalDateTime deadline, java.time.LocalDateTime now) {
        return !deadline.isAfter(now);
    }

    /** 纯判定：未破线且进入 deadline 前 120 分钟窗口 = 临期提醒。 */
    static boolean shouldRemind(java.time.LocalDateTime deadline, java.time.LocalDateTime now) {
        return !isBreached(deadline, now) && deadline.minusMinutes(120).isBefore(now);
    }

    private boolean hasEvent(Long ticketId, String type) {
        Long c = slaEventMapper.selectCount(new LambdaQueryWrapper<SlaEvent>()
                .eq(SlaEvent::getTicketId, ticketId)
                .eq(SlaEvent::getType, type));
        return c != null && c > 0;
    }

    private void writeEvent(Long ticketId, String type, Long notifier) {
        SlaEvent e = new SlaEvent();
        e.setTicketId(ticketId);
        e.setType(type);
        e.setAt(LocalDateTime.now());
        e.setNotifierId(notifier);
        slaEventMapper.insert(e);
    }

    private String fromStatusOf(Ticket t) {
        return t.getStatus();
    }
}
