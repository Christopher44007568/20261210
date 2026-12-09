# pack-indexer

纯 Python 标准库实现的 Git pack 索引器，重点处理 OFS/REF delta、跨包 base
确认、依赖次序、链完整性和尾部摘要校验。运行环境只需要 Python 3.10+，不依赖
Git 可执行文件或第三方包。

## 快速开始

```bash
# 输出每个对象一行 JSON，顺序保证 base 先于 delta
python3 -m pack_indexer /path/to/pack-xxxx.pack --format jsonl

# 输出完整报告（含 pack/idx 校验、统计和 records）
python3 -m pack_indexer /path/to/pack-xxxx.pack --format json --summary

# 直接检查 Git 仓库中的全部 pack
python3 -m pack_indexer /path/to/repository --format table

# 或使用可执行入口
./bin/pack-index /path/to/pack-xxxx.idx --format table
```

也可以使用 API：

```python
from pack_indexer import index_pack, index_repository

report = index_pack("/path/to/pack-B.pack")
for item in report.records:
    print(item.order, item.oid, item.type, item.decompressed_length, item.base)

repository_report = index_repository("/path/to/repo")
```

## 输出字段

每条记录包含题目要求的三项核心信息，并附加恢复与校验证据：

- `type`：恢复后的最终 Git 对象类型，如 `commit`、`tree`、`blob`、`tag`。
- `pack_type`：pack 条目的原始类型，如 `blob`、`ofs-delta`、`ref-delta`。
- `decompressed_length`：zlib 解压当前 pack 载荷后的精确长度；普通对象是对象
  内容长度，delta 条目是 delta 指令流长度。
- `object_length`：应用 delta 后得到的最终对象内容长度。
- `base`：base 依赖的规范表示；REF 为 20 字节 OID 的十六进制，OFS 在已有
  OID 时也输出 base OID，否则回退为 `offset:<pack-offset>`。
- `base_kind`：`root`、`ofs`、`ref` 或 `loose`。
- `base_oid`、`base_offset`、`base_pack`：base 的精确定位信息。
- `order`：依赖优先的输出序号；父/base 一定出现在子/delta 之前。
- `sha1_verified`、`checksum_verified`：恢复对象 OID、pack 尾部 SHA-1 和 idx
  尾部 SHA-1 的校验结果。

JSON 同时提供兼容别名 `sha`、`length`、`size`（等于 `decompressed_length`）
和 `final_length`（等于 `object_length`）。

`--format json` 的 `records` 与 `--format jsonl` 一致；`--format table` 输出
TSV 便于快速检查。

## 链与跨包语义

- 解析 pack v2/v3 头部、256 项 fanout、idx v2 OID/CRC/offset 表和大 offset。
- 支持 `OFS_DELTA` 的负偏移编码和 `REF_DELTA` 的 20 字节 base OID。
- 自动发现同一 pack 目录中的其他 pack，也可通过仓库目录加载全部 pack 和 loose
  对象；REF base 必须能定位并完整验证后，子对象才会提交到结果集。
- 先构建依赖图并做环检测，再按父先子后的确定性 DFS 顺序恢复；物理顺序中的
  后置 REF base 会被延后到调度点，不会按字节扫描顺序错误输出。
- 长链按“当前对象 + 下一级结果”流式推进，不缓存整条链的中间对象；记录元数据
  与索引表是线性的，但解压对象常驻空间不随链长累积。
- 以下情况直接抛出错误且不返回成功报告：缺失 base、OFS 断开、依赖环、同一 pack
  内重复 OID、delta 越界或指令非法、恢复 OID 与 idx 不一致、pack/idx 尾部摘要
  不匹配。

## 验证

```bash
python3 run_all_tests.py
# 或
python3 -m unittest tests.test_pack_indexer -v

bash scripts/run_checks.sh
python3 benchmarks/benchmark_pack.py throughput --size-mb 64 --chain 4
python3 benchmarks/benchmark_pack.py chain --length 20000 --object-bytes 256
```

测试使用自造 pack/idx 夹具，并包含真实 Git 生成的 OFS/REF delta 对照；覆盖
跨包 REF、同包乱序 REF、800 级 OFS 链、缺失 base、断开偏移、环、重复 OID、
尾部篡改和错误 idx OID。

## 性能与资源

在本容器（Ubuntu 24.04，Python 3.12，无第三方依赖）的 64 MiB 高熵对象
夹具上，CLI 端到端处理约 0.15–0.24 秒，折合约 284–455 MB/s；`/usr/bin/time`
测得峰值 RSS 约 89 MB，低于 `1.5 × 64 MiB = 96 MiB` 的对象体积界限。API
基准脚本三轮最小计时约 708 MB/s，结果保存在
`artifacts/benchmark-throughput.json`。20,001 个对象、链深 20,000 的合成链
CLI 也可在约 1.20 秒内完成并验证相邻 base 次序；同一夹具的 idx/pack 也能通过
`git verify-pack`。

实现使用分块流式读取和 zlib C 解压，恢复阶段复用 pack 文件句柄；SHA-1、zlib
和 delta 切片均在 C/字节缓冲层完成，delta copy 按 1 MiB 分块，避免大复制
指令产生额外整对象副本。

## 目录

- `pack_indexer/pack.py`：pack/idx 读取、流式边界扫描、摘要和 loose 对象。
- `pack_indexer/idx.py`：Git idx v2 解析与校验。
- `pack_indexer/delta.py`：Git delta 指令解码和应用。
- `pack_indexer/repository.py`：多包 OID 目录、依赖图、拓扑调度和链恢复。
- `pack_indexer/cli.py`：JSONL/JSON/TSV 命令行接口。
- `tests/`：单元测试和确定性 pack 夹具工厂。
- `benchmarks/benchmark_pack.py`：吞吐与长链内存基准。
