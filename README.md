# pgframe — PostgreSQL 会话消息拆分与状态跟踪

零第三方依赖的 C11 实现，用于从任意字节切分到达的 PostgreSQL 3.0 会话流中完成消息分帧、类别识别和会话状态跟踪。核心解析器不缓存消息正文，只组装最多 8 字节帧头，并按长度字段跳过/流式投递正文，因此可以处理远超每会话 64 KiB 的 COPY、复制或查询正文。

## 验收结果

在当前容器（GCC 13.3、16 CPU）上运行 `./run_tests.sh`：

- 正确性检查：`7838` 项断言全部通过，覆盖整块、逐字节、3/7 字节和固定随机切分的等价性。
- 内存安全：`ASan + UBSan` 全量测试通过。
- 吞吐门限：256 MiB/轮、64 KiB 喂入块，并启用逐字节求和 sink；best-of-3 约 `5.3 GB/s`，远高于 `400 MB/s` 门限。
- 单会话解析状态：`sizeof(pgf_session) = 5216` 字节，低于 `65536` 字节；状态结构无动态 payload 缓存。
- 1000 个会话使用连续 `1000 * sizeof(pgf_session)` 存储并分别喂入唯一 `BackendKeyData`，另做 32 会话逐字节交错喂入，键和 `ReadyForQuery` 状态无串线。

结构化基准报告由 `build/pgf_bench` 写入 `artifacts/benchmark-report.json`，测试日志写入 `artifacts/test.log`、`artifacts/asan.log` 和 `artifacts/bench.log`。

## 覆盖范围

| 阶段 | 线协议内容 |
| --- | --- |
| 启动 | 无类型 `StartupMessage`（协议 3.0/3.2、`user`/`database`/`replication`）、`SSLRequest`、`GSSENCRequest`、`CancelRequest`、单字节协商响应 `S/N/G` |
| 启动握手 | `R` Authentication（含 `AuthenticationOk` 类型 0）、`S` ParameterStatus、`K` BackendKeyData（PID + 4 字节传统密钥或 3.2 变长密钥）、`E` ErrorResponse 字段、`Z` ReadyForQuery（`I/T/E`） |
| 简单查询 | `Q` Query；识别 `START_REPLICATION` 前缀提示 |
| 扩展协议 | `P` Parse、`B` Bind、`D` Describe、`E` Execute、`C` Close、`H` Flush、`S` Sync、`X` Terminate、`F` FunctionCall；服务端 `1/2/3`、`t`、`T`、`D`、`C`、`I`、`n`、`s`、`A`、`V` FunctionCallResponse、`v` NegotiateProtocolVersion |
| COPY | `G` CopyInResponse、`H` CopyOutResponse、`W` CopyBothResponse；双向 `d` CopyData、`c` CopyDone、`f` CopyFail；Copy 响应格式/列数和结束状态 |
| 复制 | Startup 的 `replication=true/database`、`START_REPLICATION`、`W` CopyBoth、复制模式中的 `d/c` 与 `C REPLICATION` |
| 容错 | 未知消息类型按声明长度完整跳过，不影响下一条；非法长度/启动码和截断流返回稳定绝对偏移；PostgreSQL `E` 字段中的 `P/p/L/C/S/M/F/R` 被增量解析 |

## 构建与测试

```bash
./run_tests.sh

# 或分步
make all
make test
make asan
make bench
```

只构建静态库：

```bash
make build/libpgframe.a
```

基准可调整：

```bash
build/pgf_bench --bytes 536870912 --chunk 65536 --runs 5 \
  --report artifacts/benchmark-report.json
```

## API 快速示例

```c
#include "pgframe/pgframe.h"

static void on_frame(pgf_session *s, const pgf_frame_info *f, void *user) {
    const pgf_state *st = pgf_session_state(s);
    printf("dir=%d cat=%d type=0x%02x offset=%llu len=%u key=%u/%u ready=%c\n",
           f->direction, f->category, f->type,
           (unsigned long long)f->frame_offset, f->length,
           st->backend_key.pid, st->backend_key.secret,
           (char)st->ready);
}

int main(void) {
    pgf_session *s = pgf_session_new();
    pgf_session_set_callbacks(s, on_frame, NULL, NULL);

    /* 真实连接的第一个 client 包默认是 Startup/Request，使用默认模式。 */
    pgf_session_feed(s, PGF_DIR_CLIENT, startup_bytes, startup_len);
    pgf_session_feed(s, PGF_DIR_SERVER, server_bytes, server_len);

    int rc = pgf_session_finish(s); /* 流自然结束时检查是否只剩半包 */
    if (rc != PGF_OK) {
        const pgf_parse_error *e = pgf_session_error(s);
        fprintf(stderr, "%s at frame=%llu offset=%llu\n",
                pgf_status_name(rc),
                (unsigned long long)e->frame_start,
                (unsigned long long)e->offset);
    }

    pgf_session_free(s);
    return 0;
}
```

如果输入是从启动后的中间字节开始的抓包/代理流，先切换客户端为类型化消息模式：

```c
pgf_session_set_client_startup_mode(session, false);
```

## 交付契约与内存边界

- `on_frame` 只在一个线消息的长度和正文全部消费完成后触发，帧信息中的偏移是方向流内的绝对字节偏移，与 `feed` 切块方式无关。
- `on_payload` 是可选的零拷贝正文块回调；`data` 仅在回调期间有效。需要长期保留正文的消费方必须自行按策略复制或落盘，解析器不会替上层无界缓存。
- 不设置 `on_payload` 时，解析器对普通正文只维护 `payload_remaining` 并推进游标；对 `K/Z/R/E/G/H/W` 等控制消息使用小型增量状态机抽取字段。
- 每个 `pgf_session` 内嵌 client/server 两个独立 framer 和状态，不共享可变状态；1000 个会话的总内存为 `1000 * sizeof(pgf_session)` 的线性上界。
- 未知类型只要长度合法就归类为 `PGF_CAT_UNKNOWN` 并继续下一帧。长度字段非法或启动码无法识别时，解析器在精确位置锁定错误；协议没有内置重同步标记，因此不会猜测并吞掉后续字节。
- `pgf_session_finish` 用于检测调用方认为流已结束但仍有帧头/正文未完成的情况，返回 `PGF_TRUNCATED_STREAM` 和稳定位置。

## 目录

```text
include/pgframe/pgframe.h   公开 API、枚举和状态结构
src/pgframe.c               分帧、分类、增量字段解析和会话状态机
tests/test_pgframe.c        协议夹具、切分等价、边界、资源与隔离测试
bench/pgf_bench.c           吞吐/内存门限与 JSON 报告
run_tests.sh                 构建 -> 测试 -> ASan/UBSan -> 基准
artifacts/                   测试日志和基准 JSON
```

## 范围说明

该组件解析 PostgreSQL 线协议消息边界和明文协议状态。SSL/GSS 请求及协商单字节会被识别；若协商后进入 TLS 记录层，应由 TLS 终止层解密后再把 PostgreSQL 字节送入本解析器。
