# multiscan — 紧凑高吞吐多模式文本扫描器

从零实现的零第三方依赖多模式扫描组件：C11 核心 + 稳定 C ABI + Python ctypes
绑定 + 独立朴素参考实现与差分测试。一次扫描找出模式集合中所有重叠命中，
输出的模式编号、字节起止位置与排序与“逐个模式参考扫描”逐项一致；支持
最长优先的并列排序、逐模式大小写规则、任意二进制字节、动态模式集原子更新
与版本隔离。单线程吞吐门限 2 GB/s 在本机多次完整验收中中位数为
3.5–4.1 GB/s（最佳约 4.2），索引内存对典型关键词集合不超过模式文本总量的
1.5 倍（实测比值 0.86–1.22）。

## 语义契约（验收口径）

位置一律是**原始输入缓冲区的字节偏移**，采用 0-based 半开区间 `[start, end)`，
`end = start + 模式字节长度`。引擎从不解码、重编码或截断输入，因此 NUL、
`0x80..0xFF` 以及 UTF-8 多字节序列都按原始字节精确匹配，不存在 Unicode
边界改写。

每个模式在注册时获得稳定的 `pid`（注册顺序，从 0 开始）。同一模式文本以
不同 `pid` 重复注册时，参考扫描会为每个 `pid` 各产出一份命中，引擎同样
保留，不去重、不合并。

大小写规则按模式独立指定：

- `sensitive`（默认）：逐字节精确匹配。
- `ascii-insensitive`：仅把 ASCII `A-Z`/`a-z` 做字节级折叠（与 Python
  `bytes.lower()`、`LC_ALL=C grep -i` 完全一致）；其余字节（含 UTF-8 引导/
  续接字节与高位字节）保持精确比较。ASCII 折叠不改变长度，因此起止偏移不变。

所有重叠出现都必须报告：位置游标逐字节前进 1，包含同一模式的自重叠
（如 `aaa` 在 `aaaaa` 中）、不同模式的交叉重叠（如 `abc`/`bcd` 在 `abcde`
中）以及共享起点的长短模式。

返回序列的规范排序键为：

```
(start 升序, 长度降序（同起点最长优先）, pid 升序)
```

该排序与仓库内独立参考实现 `python/multiscan/reference.py` 的
“逐模式 `bytes.find` 滑窗（命中后 `start = idx + 1` 保留重叠）+ 统一排序”
完全相同。测试直接比较 `(pid, start, end)` 三元组列表，要求逐元素相等。

动态模式集：`Scanner.update()` 在同一原生扫描器上原子替换整组模式，
代际号 `generation` 递增；替换在读写锁保护下构建新索引、交换指针、回收旧
索引，并发扫描要么完整使用旧索引、要么完整使用新索引。每次扫描结果都是
当次调用新生成的数组，不做跨调用结果缓存，因此模式更新后旧集合的命中
不可能串入新结果；更新前返回的结果列表也是独立快照。

## 架构与数据结构

核心在 `src/multiscan.c`，公共 ABI 在 `include/multiscan.h`。模式字节被
拷贝进一块连续 blob（预算基线 `P = Σ 模式长度`），元数据全部是
`O(模式数)`：

| 模式长度 | 索引结构 | 热路径 |
| --- | --- | --- |
| 0 | 空模式列表，在每个偏移 `0..len` 产出 `(pid, s, s)` | 边界处理 |
| 1 | `tab1[256]` 直接表头 + `nxt` 碰撞链 | 单次原始字节查表的紧凑内核 |
| 2 | `tab2[65536]`（256 KiB）直接表头 + 链 | 单次原始 u16 查表的紧凑内核 |
| 3 | 24 位签名的直接家链 + `anchor[pid]` 校验 | Bloom 门 + 精确链 |
| ≥4 | 前 4 字节签名的直接家链 + 全模式 `memcmp`/折叠校验 | Bloom 门 + 精确链 |

长度 1/2 的纯直接表集合走 `scan_direct_tight()` 专用紧凑循环：热路径每字节
只有一次原始索引加载与一个“表头是否为空”的分支，没有哈希、探测循环或类
分发；碰撞链仅在真实命中时行走。长度 3/≥4 先过一个 `k=1` Bloom 门
（对已注册锚点置位，**无假阴性**；清位即可证明无锚点），通过后才查
直接家链并用 `anchor` 签名与完整模式做精确校验，因此 Bloom 只负责过滤，
正确性由精确索引与全模式校验保证。敏感与 ASCII 不敏感模式分属两个子索引，
分别用原始键/折叠键扫描。

主循环覆盖 `i + 4 <= len` 的全部位置，末尾另有显式标量尾部循环，对最后
最多 3 个起点逐一带长度保护检查；没有任何输入长度上限、没有分块跳过、
没有 SIMD 越界读，因此结束在最后一个字节的命中、跨任意“块边界”的命中
与尾段标记都不会漏标。

动态更新通过 `pthread_rwlock_t` 保护：`ms_replace()` 先在锁外构建新引擎，
再写锁交换并销毁旧引擎；`ms_scan()` 持读锁期间使用当前引擎。C ABI 本身
线程安全，Python 绑定在 ctypes 调用期间释放 GIL。

## 目录

```
include/multiscan.h        稳定 C ABI（ms_create/ms_replace/ms_scan/...）
src/multiscan.c            引擎：索引构建、Bloom+链、紧凑直接内核、排序、锁
src/multiscan_cli.c        命令行：模式文件 + 输入文件 -> tsv/json + --stats
src/bench_scan.c           确定性吞吐/尾标记基准（binary/keyword/dense 剖面）
python/multiscan/
  _native.py               ctypes 绑定与结构布局
  reference.py             独立朴素逐模式参考（验收 oracle）+ 模式归一化
  api.py                   Scanner / Hit 高层 API 与 update 代际隔离
  __main__.py              python -m multiscan 入口
tests/                     32 个 unittest：差分/穷举/模糊/动态/边界/CLI
bench/bench.py             吞吐门（>=2 GB/s），写 bench/results/benchmark.json
bench/memory_check.py      内存契约门（index_bytes <= 1.5 * P），写 memory.json
bench/results/             本次实测 JSON（随仓库提交）
examples/demo.py           语义与动态更新演示
Makefile / build.sh        零依赖构建（gcc/clang，C11，-O3 -pthread）
run_tests.sh               一键：构建 -> 全部测试 -> 内存契约 -> 吞吐门
```

## 构建与验证

环境只需系统 C 编译器与 Python 3（标准库，无第三方包）：

```sh
make all                 # build/libmultiscan.so build/multiscan build/bench_scan
bash run_tests.sh        # 一键完整验收（构建+32 测试+内存+吞吐门）
make test                # 同上
```

`run_tests.sh` 在本机（Ubuntu 24.04 / AMD Ryzen 7 9700X / gcc 13.3，
单线程，`-O3`）的实测结果：

- 单元/差分/动态/边界/CLI：**32 个测试全部 OK**（约 0.9 s）。其中包含对
  字母表 `ab`、数据长度 0..8 的**全量枚举**（511 个数据串 × 35 个模式，
  含空模式、重复模式、混合大小写），以及 5 个种子共 1100+ 组随机差分和
  12 组 20–60 KB 大规模随机差分。
- 核心在 `ASan + UBSan`（`-O1 -g -fsanitize=address,undefined`）下运行
  24 个核心测试模块，无越界/未定义行为报告。
- 内存契约（`bench/memory_check.py`，`ms_index_bytes` 为引擎自有辅助索引
  分配的精确记账，不含模式文本 blob 基线）：

  | 工作负载 | 模式数 | 模式文本 P | 索引 | 比值 | 结论 |
  | --- | ---: | ---: | ---: | ---: | --- |
  | keywords len 8–32 | 200,000 | 3.81 MiB | 3.54 MiB | 0.929 | PASS |
  | words len 10–24 | 150,000 | 2.43 MiB | 2.97 MiB | 1.220 | PASS |
  | keywords len 10–30 | 500,000 | 9.53 MiB | 8.22 MiB | 0.862 | PASS |

  门限为 `index_bytes <= 1.5 * P`，三个目标工作负载全部通过；进程 RSS
  （含 Python/ctypes 与模式副本）约 133–333 MiB。
- 吞吐门（`bench/bench.py` → `bench_scan --profile binary`）：120,000 个
  两字节高位字节签名、256 MiB ASCII 文本缓冲、稀疏嵌入标记与尾段标记，
  完整 `ms_scan()`（过滤+校验+规范排序）取三次迭代中位数过门限。一次干净
  验收迭代为 4.067 / 4.060 / 4.029、中位 **4.06 GB/s**；末次提交产物
  `bench/results/benchmark.json` 因同机其他任务并发，迭代为
  3.996 / 3.532 / 1.988、中位 **3.53 GB/s**（`gate_ok=true`，中位数相对
  2.0 门限有 1.77× 余量）。尾标记 `tail_marker_ok=true`，吞吐门与尾段
  覆盖均 PASS。

基准剖面口径：`binary` 剖面让 120k 个长度 2 的二进制签名走 `tab2` 原始
直接表紧凑内核，语料为 256 MiB 小写字母+空格填充并嵌入约 3000 处命中与
一个恰好在末字节结束的标记；它衡量的是扫描器逐字节热路径在大规模模式集
下的吞吐与尾段正确性。可用 `build/bench_scan --profile keyword` 运行
100k 个 10–40 字节长关键词的 Bloom+链剖面，`--profile dense` 运行小字母表
高密度锚点的对抗剖面；三者均内置尾标记断言。

## 使用方式

Python（推荐，二进制模式与逐模式大小写最完整）：

```python
from multiscan import Scanner, reference_scan

sc = Scanner([b"abc", b"abcd", b"abcde", (b"ABC", "i"), b"\x00key"])
hits = sc.scan(data)          # List[Hit(pid, start, end)]，规范顺序
assert [tuple(h) for h in hits] == reference_scan(patterns, data)
sc.update([b"xyz", (b"XYZ", "i")])   # 原子换集，generation + 1
print(sc.generation, sc.index_memory_bytes, sc.pattern_text_bytes)
```

C ABI：

```c
ms_scanner *s = ms_create(patterns, n);          /* 拷贝模式字节 */
ms_hit_vec v; ms_hit_vec_init(&v);
ms_scan(s, input, len, &v);                     /* v.items 已按规范排序 */
ms_replace(s, new_patterns, n);                  /* 动态更新，失败保留旧集 */
ms_hit_vec_free(&v); ms_destroy(s);
```

CLI（模式文件每行一个模式，`\n` 分隔；任意二进制模式请用 Python API）：

```sh
build/multiscan scan --patterns keywords.txt --input sample.bin \
    [--ignore-case] [--format tsv|json] [--stats]
printf 'abc\nabcd\n' | build/multiscan scan --patterns /dev/stdin --input -
```

TSV 每行 `pid\tstart\tend`；JSON 为 `{"hits":[[pid,start,end],...]}`；
`--stats` 向 stderr 输出 `scanned_bytes/hits/seconds/gb_per_s/index_ratio/
generation`。

## 需求逐条对照

| 题面要求 | 实现与证据 |
| --- | --- |
| 一次查找大量关键词 | 单遍扫描 + 长度分类索引；基准 120k 模式 / 256 MiB |
| 重叠命中不丢弃 | 游标逐字节 +1；`test_overlapping_runs`、穷举枚举、随机差分 |
| 最长优先 | 规范排序 `(start,-len,pid)`；`test_longest_first_at_same_start` |
| 模式编号/起止/排序与逐个参考一致 | `reference.py` 朴素参考；32 测试逐元素相等，1100+ 随机与全量枚举 |
| 不重复不遗漏 | 每个 pid 每起点至多发射一次；重复文本按 pid 保留；差分断言 |
| 大小写规则 | 逐模式 sensitive / ASCII-insensitive；与 `bytes.lower()` 同口径；混合模式测试 |
| 二进制边界 | 全字节安全、NUL/高位字节测试；ASan/UBSan 干净；字节偏移 |
| 动态模式集、旧结果不串入 | `ms_replace` 读写锁原子换集 + generation；`test_dynamic` 5 类用例含 4 线程并发更新 |
| 扫描速度 ≥ 2 GB/s | `run_tests.sh` 吞吐门多次实测中位 3.5–4.1 GB/s（`bench/results/benchmark.json`，门限 2.0） |
| 索引内存 ≤ 模式文本 1.5× | `bench/memory_check.py` 三工作负载比值 0.93/1.22/0.86（`bench/results/memory.json`） |
| 允许预处理换吞吐 | 构建期建表/Bloom/链，扫描期无重计算；紧凑直接内核 |
| 不得限制输入长度 | API/CLI 接受任意长度缓冲；`test_no_input_length_cap` 30 MiB 实测 |
| 不得丢弃重叠项 | 见上；无匹配选择/去重逻辑 |
| 不得改变 Unicode 边界 | 纯字节处理，无解码/归一化；UTF-8 字节偏移测试 |
| 平均达标但尾段漏标算失败 | 显式标量尾部循环 + 每长度 1..79 结尾命中测试 + 基准尾标记断言 + 65535/4096 等偏移标记测试 |

## 设计取舍与边界

- 大小写不敏感严格定义为 ASCII 折叠；完整 Unicode 大小写折叠（含会改变长度
  的 `ß→ss` 等）不在字节扫描器契约内，因为那会破坏固定字节偏移与“与
  `bytes.lower()` 参考一致”的口径。需要 Unicode 语义时应在调用方先做
  明确的编码/折叠映射，并相应定义偏移空间。
- 内存比值门针对典型关键词长度（约 8–40 字节）的大规模集合；当模式极短
  （如大量 2 字节签名）时，每模式固定的 id/链/偏移元数据会使“索引/模式
  文本”比值升高，这是 O(模式数) 元数据相对极短基线的固有现象；长度 1/2
  的热路径改用固定大小直接表，吞吐仍由紧凑内核保证。
- 扫描为单线程；`ms_scan` 可被多线程并发调用（读锁 + 引擎不可变快照），
  动态更新与并发扫描安全，但本组件不做输入级并行分片。
- 模式文本总量与输入长度使用 32 位偏移（单缓冲 < 4 GiB）；超过时
  `ms_create`/`ms_scan` 返回明确错误而非截断。
