package com.ssafy._dollars.domain.chat.constant;

public final class AiEventTypes {

    public static final String AI_RESPONSE_REQUESTED = "AI_RESPONSE_REQUESTED";
    public static final String AI_JOB_STARTED = "AI_JOB_STARTED";
    public static final String AI_TOOL_STARTED = "AI_TOOL_STARTED";
    public static final String AI_TOOL_COMPLETED = "AI_TOOL_COMPLETED";
    public static final String AI_TOOL_FAILED = "AI_TOOL_FAILED";
    public static final String AI_JOB_COMPLETED = "AI_JOB_COMPLETED";
    public static final String AI_JOB_FAILED = "AI_JOB_FAILED";
    public static final String AI_JOB_TIMED_OUT = "AI_JOB_TIMED_OUT";
    public static final String AI_JOB_CANCELLED = "AI_JOB_CANCELLED";

    private AiEventTypes() {
    }
}
