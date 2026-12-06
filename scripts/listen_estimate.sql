-- 天级外听量粗估：同一 slug、同一 /24 在 30 分钟内算一次会话。
-- 用法：psql "$PODCAST_DSN" -f scripts/listen_estimate.sql
WITH hits AS (
    SELECT slug,
           ip_masked,
           requested_at,
           requested_at - (ROW_NUMBER() OVER (
               PARTITION BY slug, ip_masked ORDER BY requested_at
           ) * INTERVAL '30 minutes') AS session_group
    FROM podcast_request_log
    WHERE status_code = 302
      AND requested_at >= now() - INTERVAL '30 days'
)
SELECT date_trunc('day', min(requested_at)) AS day,
       slug,
       count(DISTINCT ip_masked)                AS networks,
       count(DISTINCT session_group)            AS estimated_sessions
FROM hits
GROUP BY day, slug
ORDER BY day DESC, estimated_sessions DESC;
