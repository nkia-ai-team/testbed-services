package com.civilpetition.web;

import jakarta.servlet.http.HttpSession;

import java.io.Serializable;

/** 세션에 담는 로그인 사용자. 두 WAS 가 세션을 복제하므로(server.xml Cluster, web.xml distributable) 직렬화할 수 있어야 한다. */
public record SessionUser(long userId, String role, Integer deptId) implements Serializable {

    static final String KEY = "petition.user";

    static SessionUser of(HttpSession session) {
        if (session == null) {
            return null;
        }
        Object value = session.getAttribute(KEY);
        return value instanceof SessionUser user ? user : null;
    }

    boolean isStaff() {
        return "STAFF".equals(role);
    }
}
