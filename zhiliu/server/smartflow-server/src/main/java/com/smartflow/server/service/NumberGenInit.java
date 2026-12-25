package com.smartflow.server.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.smartflow.pojo.entity.*;
import com.smartflow.server.mapper.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.util.List;
import java.util.function.Function;

/**
 * 发号器启动 seed：把库内「当日各前缀最大序号」写进 Redis（SET NX），
 * 保证重启/多实例后号段与库内已用号衔接（gen:{prefix}:{date}）。
 */
@Component
public class NumberGenInit implements ApplicationRunner {

    private static final Logger log = LoggerFactory.getLogger(NumberGenInit.class);

    private final LeaveMapper leaveMapper;
    private final ExpenseMapper expenseMapper;
    private final TicketMapper ticketMapper;
    private final RoomBookingMapper bookingMapper;
    private final PurchaseRequestMapper purchaseMapper;
    private final NumberGen numberGen;

    public NumberGenInit(LeaveMapper leaveMapper,
                         ExpenseMapper expenseMapper,
                         TicketMapper ticketMapper,
                         RoomBookingMapper bookingMapper,
                         PurchaseRequestMapper purchaseMapper,
                         NumberGen numberGen) {
        this.leaveMapper = leaveMapper;
        this.expenseMapper = expenseMapper;
        this.ticketMapper = ticketMapper;
        this.bookingMapper = bookingMapper;
        this.purchaseMapper = purchaseMapper;
        this.numberGen = numberGen;
    }

    @Override
    public void run(ApplicationArguments args) {
        String today = LocalDate.now().toString();
        int maxL = maxNo(leaveMapper.selectList(
                new LambdaQueryWrapper<LeaveRequest>().likeRight(LeaveRequest::getLeaveNo, "L-" + today)),
                LeaveRequest::getLeaveNo);
        int maxE = maxNo(expenseMapper.selectList(
                new LambdaQueryWrapper<Expense>().likeRight(Expense::getExpenseNo, "E-" + today)),
                Expense::getExpenseNo);
        int maxT = maxNo(ticketMapper.selectList(
                new LambdaQueryWrapper<Ticket>().likeRight(Ticket::getTicketNo, "T-" + today)),
                Ticket::getTicketNo);
        int maxM = maxNo(bookingMapper.selectList(
                new LambdaQueryWrapper<RoomBooking>().likeRight(RoomBooking::getBookingNo, "M-" + today)),
                RoomBooking::getBookingNo);
        int maxP = maxNo(purchaseMapper.selectList(
                new LambdaQueryWrapper<PurchaseRequest>().likeRight(PurchaseRequest::getDemandNo, "P-" + today)),
                PurchaseRequest::getDemandNo);
        numberGen.seed("L", maxL);
        numberGen.seed("E", maxE);
        numberGen.seed("T", maxT);
        numberGen.seed("M", maxM);
        numberGen.seed("P", maxP);
        log.info("[NumberGen] seeded today max seq L={} E={} T={} M={} P={}", maxL, maxE, maxT, maxM, maxP);
    }

    private <T> int maxNo(List<T> rows, Function<T, String> noFn) {
        int max = 0;
        for (T r : rows) {
            String no = noFn.apply(r);
            if (no == null) {
                continue;
            }
            int i = no.lastIndexOf('-');
            if (i >= 0) {
                try {
                    max = Math.max(max, Integer.parseInt(no.substring(i + 1)));
                } catch (NumberFormatException ignore) {
                    // skip
                }
            }
        }
        return max;
    }
}
