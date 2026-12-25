package com.smartflow.server.service;


import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.smartflow.common.BusinessException;
import com.smartflow.pojo.entity.ApprovalTemplate;
import com.smartflow.pojo.entity.BalanceLedger;
import com.smartflow.pojo.entity.LeaveRequest;
import com.smartflow.pojo.entity.LeaveType;
import com.smartflow.server.approval.ApprovalEngine;
import com.smartflow.server.interceptor.AuthInterceptor.LoginUser;
import com.smartflow.server.mapper.ApprovalTemplateMapper;
import com.smartflow.server.mapper.BalanceLedgerMapper;
import com.smartflow.server.mapper.LeaveMapper;
import com.smartflow.server.mapper.LeaveTypeMapper;
import com.smartflow.server.infra.RedisSupport;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.time.temporal.ChronoUnit;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
public class LeaveService {

    private final LeaveMapper leaveMapper;
    private final LeaveTypeMapper leaveTypeMapper;
    private final ApprovalTemplateMapper templateMapper;
    private final ApprovalEngine approvalEngine;
    private final NumberGen numberGen;
    private final BalanceLedgerMapper ledgerMapper;
    private final RedisSupport redisSupport;
    private final TransactionTemplate txTemplate;

    public LeaveService(LeaveMapper leaveMapper,
                        LeaveTypeMapper leaveTypeMapper,
                        ApprovalTemplateMapper templateMapper,
                        ApprovalEngine approvalEngine,
                        NumberGen numberGen,
                        BalanceLedgerMapper ledgerMapper,
                        RedisSupport redisSupport,
                        TransactionTemplate txTemplate) {
        this.numberGen = numberGen;
        this.leaveMapper = leaveMapper;
        this.leaveTypeMapper = leaveTypeMapper;
        this.templateMapper = templateMapper;
        this.approvalEngine = approvalEngine;
        this.ledgerMapper = ledgerMapper;
        this.redisSupport = redisSupport;
        this.txTemplate = txTemplate;
    }

    /** 真实余额 = SUM(sf_balance_ledger.change_amt)（grant/leave/leave_refund 累计）。 */
    public java.math.BigDecimal balanceOf(Long userId, String leaveType) {
        var rows = ledgerMapper.selectList(new LambdaQueryWrapper<BalanceLedger>()
                .eq(BalanceLedger::getUserId, userId)
                .eq(BalanceLedger::getLeaveType, leaveType));
        java.math.BigDecimal sum = java.math.BigDecimal.ZERO;
        for (BalanceLedger r : rows) {
            sum = sum.add(r.getChangeAmt());
        }
        return sum;
    }

    /** 各 need_balance 假种的当前余额（GET /leaves/balance 用）。 */
    public Map<String, Object> balanceSummary(Long userId) {
        Map<String, Object> out = new HashMap<>();
        var types = leaveTypeMapper.selectList(new LambdaQueryWrapper<LeaveType>()
                .eq(LeaveType::getStatus, "active")
                .eq(LeaveType::getNeedBalance, true));
        for (LeaveType t : types) {
            out.put(t.getCode(), balanceOf(userId, t.getCode()));
        }
        return out;
    }

    private void refundHold(LeaveRequest leave) {
        // 撤回/驳回 → 回滚 submit 时的扣减（幂等：只回滚一次）
        if (leave.getBalanceHold() == null || leave.getBalanceHold().signum() <= 0
                || leave.getBalanceBefore() == null) {
            return;
        }
        Long dup = ledgerMapper.selectCount(new LambdaQueryWrapper<BalanceLedger>()
                .eq(BalanceLedger::getBizType, "leave_refund")
                .eq(BalanceLedger::getBizId, leave.getId()));
        if (dup != null && dup > 0) {
            return;
        }
        BalanceLedger back = new BalanceLedger();
        back.setUserId(leave.getUserId());
        back.setLeaveType(leave.getType());
        back.setChangeAmt(leave.getBalanceHold());
        back.setBizType("leave_refund");
        back.setBizId(leave.getId());
        back.setReason("withdraw/reject refund");
        back.setCreatedAt(java.time.LocalDateTime.now());
        ledgerMapper.insert(back);
    }

    /** 提交请假：per-user 锁必须包住整个事务（检查→建单→台账扣减→commit）。
     *  原实现锁只包检查段、unlock 先于 ledger 写入与 commit——T2 可在 T1 提交前读到旧余额 → 并发超扣。 */
    public LeaveRequest submit(LoginUser user, LeaveRequest req) {
        LeaveType type = leaveTypeMapper.selectOne(new LambdaQueryWrapper<LeaveType>()
                .eq(LeaveType::getCode, req.getType())
                .eq(LeaveType::getStatus, "active"));
        if (type == null) {
            throw new BusinessException("假种不存在或已停用: " + req.getType());
        }
        if (!Boolean.TRUE.equals(type.getNeedBalance())) {
            return txTemplate.execute(status -> submitTx(user, req, type));
        }
        String lockKey = "lock:leave:" + user.uid() + ":" + type.getCode();
        // TTL 30s：锁包住整个 submitTx（含审批链多次写库），5s 慢时先过期会失去互斥
        String lockToken = redisSupport.tryLock(lockKey, 30000);
        if (lockToken == null) {
            throw new BusinessException(409, "操作过于频繁，请稍后重试");
        }
        try {
            // execute 返回时事务已 commit，再 unlock——后到者读到的必然是扣减后的余额
            return txTemplate.execute(status -> submitTx(user, req, type));
        } finally {
            redisSupport.unlock(lockKey, lockToken);
        }
    }

    private LeaveRequest submitTx(LoginUser user, LeaveRequest req, LeaveType type) {
        if (req.getStartDate() == null || req.getEndDate() == null) {
            throw new BusinessException("起止日期必填");
        }
        if (req.getEndDate().isBefore(req.getStartDate())) {
            throw new BusinessException("结束日期不能早于开始日期");
        }
        if (req.getReason() == null || req.getReason().isBlank()) {
            throw new BusinessException("事由必填");
        }

        long days = ChronoUnit.DAYS.between(req.getStartDate(), req.getEndDate()) + 1;
        req.setDays(BigDecimal.valueOf(days));

        // 重叠校验
        Long overlap = leaveMapper.selectCount(new LambdaQueryWrapper<LeaveRequest>()
                .eq(LeaveRequest::getUserId, user.uid())
                .in(LeaveRequest::getStatus, "submitted", "pending_manager", "pending_hr", "approved", "effective")
                .le(LeaveRequest::getStartDate, req.getEndDate())
                .ge(LeaveRequest::getEndDate, req.getStartDate()));
        if (overlap != null && overlap > 0) {
            throw new BusinessException(409, "与已有假期区间重叠");
        }

        // 真实余额（sf_balance_ledger）：检查与台账扣减都在外层 per-user 锁 + 事务内（锁覆盖到 commit）
        if (Boolean.TRUE.equals(type.getNeedBalance())) {
            BigDecimal bal = balanceOf(user.uid(), type.getCode());
            if (bal.compareTo(req.getDays()) < 0) {
                throw new BusinessException(400,
                        "余额不足：当前 " + bal.stripTrailingZeros().toPlainString()
                                + " 天，需 " + req.getDays().stripTrailingZeros().toPlainString() + " 天");
            }
            req.setBalanceBefore(bal);
            req.setBalanceHold(req.getDays());
            req.setBalanceAfter(bal.subtract(req.getDays()));
        }

        req.setUserId(user.uid());
        req.setDeptId(user.deptId());
        req.setAiDraft(Boolean.TRUE.equals(req.getAiDraft()));
        req.setStatus("draft");
        req.setLeaveNo(numberGen.genNo("L"));
        leaveMapper.insert(req);

        // 链快照：按天数决定是否带 HR（读 chainPolicy）
        String chain = buildChain(type, req.getDays());
        req.setChainSnapshot(chain);

        Map<String, Object> ctx = new HashMap<>();
        ctx.put("days", req.getDays());
        Long instId = approvalEngine.start("leave", req.getId(), user.uid(), chain, ctx);
        req.setApprovalInstanceId(instId);
        req.setStatus("pending_manager");
        leaveMapper.updateById(req);

        // ledger 扣减（needBalance 才写；撤回/驳回由 refundHold 回滚）
        if (Boolean.TRUE.equals(type.getNeedBalance()) && req.getBalanceHold() != null) {
            BalanceLedger hold = new BalanceLedger();
            hold.setUserId(user.uid());
            hold.setLeaveType(type.getCode());
            hold.setChangeAmt(req.getBalanceHold().negate());
            hold.setBizType("leave");
            hold.setBizId(req.getId());
            hold.setReason("leave deduct " + req.getLeaveNo());
            hold.setCreatedAt(java.time.LocalDateTime.now());
            ledgerMapper.insert(hold);
        }
        return req;
    }

    @Transactional
    public LeaveRequest approveStep(LoginUser user, Long leaveId, boolean agree, String comment) {
        LeaveRequest leave = leaveMapper.selectById(leaveId);
        if (leave == null) {
            throw new BusinessException(404, "请假单不存在");
        }
        if (!leave.getStatus().startsWith("pending")) {
            throw new BusinessException(409, "当前状态不可审批: " + leave.getStatus());
        }
        if (agree) {
            boolean done = approvalEngine.agree(leave.getApprovalInstanceId(), user.uid(), comment);
            // 重读实例状态由引擎保证；单据状态：有 pending_hr 则 pending_hr，否则 approved
            if (done) {
                leave.setStatus("approved");
            } else {
                // 还有下一步：简单置 pending_hr（B1 单链 manager->hr）
                leave.setStatus("pending_hr");
            }
        } else {
            approvalEngine.reject(leave.getApprovalInstanceId(), user.uid(), comment);
            leave.setStatus("rejected");
            leaveMapper.updateById(leave);
            refundHold(leave);
            return leave;
        }
        leaveMapper.updateById(leave);
        return leave;
    }

    @Transactional
    public LeaveRequest withdraw(LoginUser user, Long leaveId) {
        LeaveRequest leave = leaveMapper.selectById(leaveId);
        if (leave == null || !leave.getUserId().equals(user.uid())) {
            throw new BusinessException(404, "请假单不存在");
        }
        if (!leave.getStatus().startsWith("pending") && !"submitted".equals(leave.getStatus())) {
            throw new BusinessException(409, "仅提交/审批中可撤回");
        }
        leave.setStatus("cancelled");
        leaveMapper.updateById(leave);
        refundHold(leave);
        return leave;
    }

    /** 列表五件套：分页+关键字+状态。 */
    public com.baomidou.mybatisplus.extension.plugins.pagination.Page<LeaveRequest> pageQuery(
            com.smartflow.common.PageQuery q) {
        var page = new com.baomidou.mybatisplus.extension.plugins.pagination.Page<LeaveRequest>(
                q.pageNo(), q.pageSize());
        var qw = new LambdaQueryWrapper<LeaveRequest>()
                .eq(q.hasStatus(), LeaveRequest::getStatus, q.status())
                .and(q.hasKeyword(), w -> w
                        .like(LeaveRequest::getLeaveNo, q.keyword())
                        .or()
                        .like(LeaveRequest::getReason, q.keyword()))
                .orderByDesc(LeaveRequest::getCreatedAt);
        return leaveMapper.selectPage(page, qw);
    }

    public List<LeaveRequest> myList(LoginUser user) {
        return leaveMapper.selectList(new LambdaQueryWrapper<LeaveRequest>()
                .eq(LeaveRequest::getUserId, user.uid())
                .orderByDesc(LeaveRequest::getCreatedAt));
    }

    
    private String buildChain(LeaveType type, BigDecimal days) {
        boolean needHr = "annual".equals(type.getCode()) && days.compareTo(BigDecimal.valueOf(3)) > 0
                || "sick".equals(type.getCode());
        ApprovalTemplate tpl = templateMapper.selectOne(new LambdaQueryWrapper<ApprovalTemplate>()
                .eq(ApprovalTemplate::getBizType, "leave")
                .eq(ApprovalTemplate::getStatus, "active")
                .orderByDesc(ApprovalTemplate::getVersion)
                .last("LIMIT 1"));
        String raw = tpl != null && tpl.getStepsJson() != null && !tpl.getStepsJson().isBlank()
                ? tpl.getStepsJson()
                : defaultLeaveSteps();
        return filterHrStep(raw, needHr);
    }

    static String defaultLeaveSteps() {
        return "[{\"step\":1,\"role\":\"manager\",\"mode\":\"serial\"},"
                + "{\"step\":2,\"role\":\"hr\",\"mode\":\"serial\"}]";
    }

    /** 模板含 hr 步时按 needHr 保留/剔除；保留时去掉 skipWhen，避免病假短单被跳过人事。 */
    static String filterHrStep(String stepsJson, boolean needHr) {
        try {
            var mapper = new com.fasterxml.jackson.databind.ObjectMapper();
            var list = mapper.readValue(stepsJson, java.util.List.class);
            var kept = new java.util.ArrayList<Map<String, Object>>();
            for (Object o : list) {
                @SuppressWarnings("unchecked")
                Map<String, Object> s = (Map<String, Object>) o;
                boolean isHr = "hr".equals(String.valueOf(s.get("role")));
                if (isHr && !needHr) {
                    continue;
                }
                if (isHr && needHr) {
                    s.remove("skipWhen");
                }
                kept.add(s);
            }
            if (kept.isEmpty()) {
                kept.add(java.util.Map.of("step", 1, "role", "manager", "mode", "serial"));
            }
            return mapper.writeValueAsString(kept);
        } catch (Exception e) {
            return needHr
                    ? "[{\"step\":1,\"role\":\"manager\",\"mode\":\"serial\"},{\"step\":2,\"role\":\"hr\",\"mode\":\"serial\"}]"
                    : "[{\"step\":1,\"role\":\"manager\",\"mode\":\"serial\"}]";
        }
    }
}
