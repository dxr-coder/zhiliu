package com.smartflow.server.controller;

import com.smartflow.common.Result;
import com.smartflow.pojo.entity.Notice;
import com.smartflow.server.interceptor.AuthInterceptor.LoginUser;
import com.smartflow.server.service.NoticeService;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/** 通知中心接口。 */
@RestController
@RequestMapping("/api/notices")
public class NoticeController {

    private final NoticeService noticeService;

    public NoticeController(NoticeService noticeService) {
        this.noticeService = noticeService;
    }

    @GetMapping
    public Result<List<Notice>> list(HttpServletRequest request,
                                     @RequestParam(required = false) Boolean unread,
                                     @RequestParam(required = false) String type) {
        LoginUser u = LoginUser.require(request);
        return Result.ok(noticeService.list(u.uid(), unread, type));
    }

    @GetMapping("/unread-count")
    public Result<Map<String, Long>> unread(HttpServletRequest request) {
        LoginUser u = LoginUser.require(request);
        return Result.ok(Map.of("count", noticeService.unreadCount(u.uid())));
    }

    @PostMapping
    public Result<com.smartflow.pojo.entity.Notice> publish(HttpServletRequest request,
                                                            @RequestBody java.util.Map<String, Object> body) {
        LoginUser u = LoginUser.require(request);
        com.smartflow.server.service.PermissionService.get().require(u, "notice:publish");
        String title = body.get("title") == null ? null : String.valueOf(body.get("title"));
        String content = body.get("body") == null ? null : String.valueOf(body.get("body"));
        boolean pinned = Boolean.TRUE.equals(body.get("pinned"));
        return Result.ok(noticeService.publish(u.uid(), title, content, pinned));
    }

    @PostMapping("/{id}/read")
    public Result<Void> readOne(HttpServletRequest request, @PathVariable Long id) {
        LoginUser u = LoginUser.require(request);
        noticeService.readOne(u.uid(), id);
        return Result.ok(null);
    }

    @PostMapping("/{id}/pin")
    public Result<Void> pin(HttpServletRequest request, @PathVariable Long id,
                            @RequestBody java.util.Map<String, Boolean> body) {
        LoginUser u = LoginUser.require(request);
        com.smartflow.server.service.PermissionService.get().require(u, "notice:publish");
        noticeService.pin(id, Boolean.TRUE.equals(body.get("pinned")));
        return Result.ok(null);
    }

    @PostMapping("/read-all")
    public Result<Void> readAll(HttpServletRequest request) {
        LoginUser u = LoginUser.require(request);
        noticeService.readAll(u.uid());
        return Result.ok();
    }
}
