# 播客音频：签名播放链接、稳定外链与防盗链

会员空间平台的「创始人播客栏目」音频分发服务。音频存放在客户自有对象存储的**私有桶**，
应用不代理音频字节、不复制文件，只做两件事：给小程序播放器发 2 小时的签名链接；给 RSS
enclosure 与外部播客平台一个**稳定外链**，每次请求 302 到新签发的 10 分钟签名链接。

- 后端：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16 / Redis（可选限流后端）
- 对象存储：任意 S3 兼容实现（AWS S3、MinIO、OSS/COS 的 S3 兼容层），签名由 botocore 本地计算
- 交付物：两个接口、限流配置、请求日志表与迁移、私有桶策略示例、接口测试、本 README

## 1. 两个接口

### `GET /api/mini/podcast/episodes/{episode_id}/play-url`

仅当节目 `status = published`、`hosting_mode = self_hosted`、`deleted_at IS NULL` 且
`audio_object_key` 非空时可用；其余情况一律 `404 episode_not_found`（不区分「不存在」与
「未发布」，避免被用来枚举草稿）。

```json
{
  "episode_id": "9f1c...",
  "slug": "founder-ep-012",
  "url": "https://oss.example/private-podcast/podcast/2026/founder-ep-012.mp3?X-Amz-Algorithm=...",
  "expires_at": "2026-12-06T12:30:00+00:00",
  "expires_in": 7200,
  "hosting_mode": "self_hosted",
  "content_type": "audio/mpeg"
}
```

可选请求头 `X-Org-Id`（来自登录态工单）：给了就只允许该 `org_id` 的节目，其它组织一律 404。
格式不对返回 `400 invalid_org_id`。

### `GET /podcast/audio/{slug}.{ext}`

公开稳定外链，给 RSS `<enclosure url>` 与外部播客平台抓取用：

- 命中可播放节目：`302`，`Location` 是新签发的 10 分钟签名链接，响应头
  `Content-Type: audio/mpeg`（跟随节目的扩展名/`content_type`）、`Cache-Control: no-store`
  和 `X-RateLimit-*`；
- 节目 `offline`、软删除、`hosting_mode = external`、扩展名不符、slug 不存在：立即 `404`，
  不带 `Location`；
- 同一 IP 每分钟超过 60 次：`429`，带 `Retry-After`、`X-RateLimit-Limit/Remaining/Reset`。

`ext` 与节目登记的 `audio_ext` 忽略大小写比对，避免 `EP01.MP3` 这类抓取器写法失效。

关于 `Content-Type` 的两层语义：**302 响应头**上的 `Content-Type` 取自节目登记（缺省按扩展名映射），
供不跟随跳转的抓取器判断类型；**对象存储响应**上的 `Content-Type` 是上传时写入的对象元数据，
由 `evidence/unsigned-access.txt` 里签名 GET 的 200 响应证明。两处都为 `audio/mpeg`（或该节目的实际类型）。

## 2. 数据与配置来源

| 数据 / 配置 | 来源 | 获取方式 |
| --- | --- | --- |
| 节目、slug、对象键、发布状态 | 本单 `podcast_episode` 表（`migrations/versions/2712a1_*.py`） | SQLAlchemy 查询，仅取 `published + self_hosted + 未删除` |
| 音频文件 | 客户私有桶 `PODCAST_S3_BUCKET`，键名存于 `audio_object_key` | 只签名，不读字节、不做本地副本 |
| 签名凭证 | 环境变量 `PODCAST_S3_ACCESS_KEY_ID` / `PODCAST_S3_SECRET_ACCESS_KEY` | `boto3.client("s3").generate_presigned_url` 本地签名 |
| 限流计数 | PostgreSQL `podcast_rate_limit_counter`，或 Redis（`PODCAST_RATE_LIMIT_BACKEND=redis`） | 单条 `INSERT ... ON CONFLICT ... RETURNING` 原子自增 / `INCR` + `EXPIRE` |
| 请求日志 | 本单 `podcast_request_log` 表 | 302/404 请求写入，429 不写 |
| 脱敏 IP | 请求头/对端地址，实时计算 | IPv4 取前三段（/24），IPv6 取前三段（/48），不落原文 |
| 限流键 | `PODCAST_IP_HASH_SALT` + IP 的 SHA-256 前 32 位 | 计数表/Redis 里不出现原始 IP |
| 组织身份 | 登录态/IAM 工单未落地，先由 `X-Org-Id` 请求头承接 | `app/podcast/router.py` 是唯一对接点，接 IAM 时替换该处取值 |

## 3. 运行

```bash
pip install -r requirements-dev.txt

export PODCAST_DSN='postgresql+psycopg://podcast_app@127.0.0.1:5432/podcast'
export PODCAST_S3_BUCKET='memberspace-podcast-prod'
export PODCAST_S3_REGION='us-east-1'
export PODCAST_S3_ENDPOINT_URL=''                 # 留空用 AWS，MinIO 等填 http(s) 地址
export PODCAST_S3_ACCESS_KEY_ID='...'
export PODCAST_S3_SECRET_ACCESS_KEY='...'
export PODCAST_IP_HASH_SALT='至少 8 位的随机盐'
export PODCAST_TRUST_PROXY='true'                 # 只有入口网关会覆写 X-Forwarded-For 时打开

python -m alembic upgrade head
uvicorn 'app.main:create_app' --factory --host 127.0.0.1 --port 8000
```

### 测试

测试不 mock HTTP：真 PostgreSQL 16 跑迁移与 SQL（本机验证用 16.2，CI 用 `postgres:16`
服务容器），真 moto S3 端点（回环 HTTP）验证「未签名访问被拒绝」，并用独立实现的 SigV4
校验器复核签名参数。

```bash
export PODCAST_TEST_DSN='postgresql+psycopg://postgres@127.0.0.1:5432/podcast2712_test'
export PODCAST_TEST_ADMIN_DSN='postgresql+psycopg://postgres@127.0.0.1:5432/postgres'
export PODCAST_S3_BUCKET='podcast-private-test'
export PODCAST_S3_REGION='us-east-1'
export PODCAST_S3_ENDPOINT_URL='http://127.0.0.1:9999'
export PODCAST_S3_ACCESS_KEY_ID='AKIATESTKEY0000001'
export PODCAST_S3_SECRET_ACCESS_KEY='test-secret-key-0000000000000000000000001'
export PODCAST_IP_HASH_SALT='unit-test-salt-not-for-production'
python -m alembic upgrade head
python -m pytest
python scripts/unsigned_access_probe.py --out evidence/unsigned-access.txt
python scripts/make_http_transcript.py --out evidence/http-transcript.txt
```

`PODCAST_TEST_ADMIN_DSN` 只给迁移测试建/删临时库用；不给就跳过那几条。

## 3.1 环境变量一览

| 变量 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- |
| `PODCAST_DSN` | 是 | — | 应用库连接串（`postgresql+psycopg://`），只支持 PostgreSQL |
| `PODCAST_S3_BUCKET` | 是 | — | 私有桶名 |
| `PODCAST_S3_REGION` | 是 | — | 签名区域；S3 兼容存储填其约定区域 |
| `PODCAST_S3_ENDPOINT_URL` | 否 | AWS | S3 兼容端点（MinIO/OSS/COS），留空走 AWS |
| `PODCAST_S3_ACCESS_KEY_ID` | 是 | — | 签名凭证（只读对象权限即可） |
| `PODCAST_S3_SECRET_ACCESS_KEY` | 是 | — | 签名密钥 |
| `PODCAST_S3_ADDRESSING_STYLE` | 否 | `path` | `path` 或 `virtual`，按存储实现选 |
| `PODCAST_PLAY_URL_TTL_SECONDS` | 否 | `7200` | 播放链接有效期，上限 7200 |
| `PODCAST_STABLE_LINK_TTL_SECONDS` | 否 | `600` | 稳定外链跳转目标有效期，上限 600 |
| `PODCAST_RATE_LIMIT_PER_MINUTE` | 否 | `60` | 每个 IP 每分钟的稳定外链请求数 |
| `PODCAST_RATE_LIMIT_BACKEND` | 否 | `postgres` | `postgres` 或 `redis` |
| `PODCAST_REDIS_URL` | 否 | — | 选 `redis` 后端时必填 |
| `PODCAST_IP_HASH_SALT` | 是 | — | 限流键哈希盐，至少 8 位 |
| `PODCAST_TRUST_PROXY` | 否 | `false` | 是否信任入口网关写入的 `X-Forwarded-For` |
| `PODCAST_REQUEST_LOG_ENABLED` | 否 | `true` | 关掉后不写请求日志（限流仍生效） |
| `PODCAST_TEST_DSN` | 测试 | — | pytest 使用的库 |
| `PODCAST_TEST_ADMIN_DSN` | 测试 | — | 迁移测试建/删临时库用；不填则跳过 |

## 4. 私有桶策略示例

- `deploy/bucket-policy-private.json`：`Deny` 所有**没有 SigV4 查询签名**的对象读取
  （`s3:signatureversion != AWS4-HMAC-SHA256`），以及明文传输、公开 ACL 变更；唯一 `Allow`
  给到播客应用角色，范围收敛到 `podcast/*` 前缀。
- `deploy/rate-limit.json`：限流清单（60 次/分钟、60 秒窗口、键为盐+IP 哈希、超限 429 且不写日志），
  运行时由 `PODCAST_RATE_LIMIT_*` 环境变量取同一组默认值，`tests/test_config.py` 会校验清单与代码默认值一致。
- `deploy/block-public-access.json`：四个开关全开（阻止公开 ACL、忽略既有公开 ACL、阻止公开
  桶策略、限制公开桶）。
- 渲染成客户实际桶名：

```bash
python scripts/render_bucket_policy.py --bucket memberspace-podcast-prod \
    --account-id 111122223333 --out /tmp/podcast-bucket-policy.json
```

对象存储为 S3 兼容实现、不支持 `s3:signatureversion` 条件键时，把该条 `Deny` 的条件换成
`{"StringEquals": {"aws:PrincipalType": "Anonymous"}}`（匿名请求一律拒绝，签名请求按签名主体
放行），效果等价。测试日志见 `evidence/unsigned-access.txt`：未签名 `GET` 返回 `403
AccessDenied`，带签名 `GET` 返回 `200` 与正确 `Content-Type`。

## 5. 请求日志与收听量粗估

`podcast_request_log` 每条记录：`requested_at`、`slug`、`status_code`、`ip_masked`（IPv4 前三段
/24、IPv6 前三段 /48）、`user_agent`（截断 512 字符）、`episode_id`、`duration_ms`。

- 只有 302 与 404 写日志，429 不写：被刷时不把日志表打满，302 才计入收听量。
- 写日志失败只打 WARNING，绝不影响 302 本身（监听播放不该因为日志表抖动而中断）。
- 粗估口径：同一 slug 在 30 分钟窗口内、同一 /24 的多条 302 视为一次「外部抓取会话」，用
  参考脚本 `scripts/listen_estimate.sql` 出天级报表。

## 6. 残余风险（必须写进交付说明）

- **下架前已发出的签名链接最多 2 小时后才失效**：`/play-url` 签的是 2 小时有效期，用户把链接
  复制出去后，节目被下架/软删除，这条链接在到期前仍能取到音频。我们能做的是：下架时把对象的
  键名改走（或删除对象）让旧链接立刻 404，这是运营 SOP，不在本接口内自动执行。
  应急操作（客户可执行）：把对象键改名或删除对象 → 旧链接立即 404；或临时把桶策略改成对该前缀
  全量 `Deny`（会影响所有正在播放的用户，需先公告）；或轮换签名凭证并重启应用（全部旧链接立刻
  失效，代价是所有客户端要重新取链）。影响范围仅限该 `PODCAST_S3_BUCKET` 下 `podcast/*` 前缀。
- 稳定外链每次 302 到 10 分钟链接，但外部平台可在 10 分钟内反复使用该 `Location`；RSS 客户端
  缓存 `Location` 也会带来同样的窗口。
- 请求日志只能粗估：UA 可伪造、IP 可共享（NAT/移动网络）或经代理，`/24` 聚合会低估同一网络内
  的多设备，也可能把不同用户合并。
- 限流按 IP，共享出口（企业 NAT、运营商 CGNAT）可能让正常用户一起被 429；必要时把
  `PODCAST_RATE_LIMIT_PER_MINUTE` 调高，或在网关层按 API Key 再限一层。
- 签名凭证一旦泄漏，攻击者可自行签发链接直到轮换；凭证只从环境变量读，轮换需重启进程。
- `PODCAST_TRUST_PROXY=false` 时，请求方自带的 `X-Forwarded-For` 会被忽略（默认安全）；
  反向代理部署必须显式打开，否则所有请求会共用代理 IP 的限流桶。

## 7. 对接点

| 对接方 | 现状 | 对接方式 |
| --- | --- | --- |
| 小程序会员端登录态 / IAM | 未落地 | 目前用 `X-Org-Id` 请求头；接入后改为从 token 解析 `org_id`，只改 `router.get_play_url` |
| RSS 生成器 | 未落地 | `<enclosure url="https://<host>/podcast/audio/{slug}.{ext}" type="{content_type}" length="{bytes}"/>` |
| 对象存储上传/转码 | 其它工单 | 本单只读 `audio_object_key`；上传后写入 `podcast_episode` 即可 |
| 收听量报表 | 本单只落日志 | `scripts/listen_estimate.sql` 提供天级粗估查询 |
| 管理驾驶舱 | 其它工单 | 直接读 `podcast_request_log`（只读账户） |

## 8. 测试与证据

| 证据 | 内容 |
| --- | --- |
| `evidence/tests.txt` | `python -m pytest` 全量输出 |
| `evidence/unsigned-access.txt` | 真 moto S3：未签名 403、签名 200、策略检查 |
| `evidence/http-transcript.txt` | 起真 uvicorn，逐个请求记录状态码与关键响应头 |
| `evidence/pg-version.txt` | 迁移/测试所用 PostgreSQL 版本 |
| `evidence/ci-run.md` | GitHub Actions 运行记录链接 |
