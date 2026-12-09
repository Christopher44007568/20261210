# turtle-stream — 流式 Turtle RDF 解析器

零第三方依赖的 C++17 流式 Turtle 1.1 解析器。核心目标是：任意字节/随机分块下，
三元组集合、空白节点身份和错误位置都与整块解析等价；前缀/基址在语句提交时立即
解析为最终绝对 IRI，重复前缀不会改写已输出引用；解析过程不缓存整张图。

## 覆盖范围

- `@prefix` / `@base`、空前缀、大小写敏感的 `@` 指令，以及官方测试中的 SPARQL
  风格无点 `PREFIX` / `BASE`。
- RFC 3986 相对资源解析，保留空 fragment/query、`file:///` 空 authority、重复
  斜杠和点段规范化。
- IRI、QName、PN_LOCAL 转义、百分号编码、`\uXXXX` / `\UXXXXXXXX` 与代理对。
- 单行/三引号多行字面量、转义、语言标签、`^^` 数据类型，以及整数/小数/双精度/
  布尔简写。
- 显式 `_:label`、匿名 `[]`、嵌套空白属性列表、跨行逗号和连续分号。
- RDF 集合 `(...)`：展开为确定性的 `rdf:first` / `rdf:rest` / `rdf:nil`
  链表；每个列表单元和嵌套匿名节点使用不同身份。
- 注释、CRLF/LF、任意 UTF-8 字节和块边界处的引号/数字点号消歧。
- 错误携带拼接流中的绝对字节偏移、行号和列号；逐字节与随机分块保持同一位置。

## 流式语义与身份

解析器先由增量 `StatementFramer` 识别完整语句边界。分帧状态跨 `feed()` 保留，
但只维护当前语句/块尾；语句完整后才交给递归下降解析器，并通过 sink 交付三元组。
因此可以因等待语句完整而延迟输出，却不会把未解析的前缀猜测成最终命名空间。

所有 QName 和 IRI 在该语句解析时使用当前前缀表和基址解析成绝对 IRI；`Triple`
中保存的是最终字符串。之后即使同名前缀被新声明覆盖，已经提交的三元组也不会变化。

匿名节点使用按解析顺序分配的确定性序列 ID；显式空白标签在同一解析器内归一到同一
ID。分块方式不改变语句顺序、源偏移或 ID 分配，因此逐字节、固定块和随机块运行得到
相同的规范三元组键。测试不只比较三元组数量，还比较空白节点之间的主语/宾语关系。

## 构建与验收

```bash
./run_tests.sh
```

该脚本依次执行：

1. `make -j$(nproc) all` 构建库、CLI、测试和基准；
2. `build/test_turtle`：1233 项断言，包含手工语义、80 个随机切分种子、120 个
   随机文档、逐字节切分、官方边界回归和错误位置等价；
3. `make asan`：AddressSanitizer + UndefinedBehaviorSanitizer；
4. `build/bench_turtle`：256 MiB 负载、64 KiB 喂入块、5 轮中位数和 80 MB/s
   十进制门限，报告写入 `artifacts/benchmark-report.json`。

也可以分步运行：

```bash
make test
make asan
make bench
```

开发期还使用 W3C `rdf-tests` 的 Turtle 快照做过差分：219 个清单正向动作全部
成功，94 个负向动作全部拒绝；112 个带 `.nt` 黄金结果的用例经空白节点同构比较
全部等价。可选脚本：

```bash
python3 scripts/official_diff.py \
  --suite-dir /path/to/rdf-tests/rdf/rdf11/rdf-turtle \
  --cli ./build/turtle-stream
```

## CLI

```bash
# 文件转 N-Triples；默认以文件绝对 file:// URI 作为基址
./build/turtle-stream examples/sample.ttl > sample.nt

# 显式基址和读取块大小
./build/turtle-stream --base http://example.com/base/ --chunk 1 examples/sample.ttl

# 标准输入
cat examples/sample.ttl | ./build/turtle-stream
```

成功时 N-Triples 写到 stdout；三元组数、字节数和峰值语句缓冲写到 stderr。解析
失败时退出码为 1，并输出绝对字节偏移、行、列和错误消息。

## C++ API

```cpp
#include "turtle_stream/turtle.hpp"

using namespace turtle_stream;

std::vector<Triple> graph = parse_document(source, Options{});

StreamParser parser(Options{/*base_iri=*/"http://example.com/"},
                    [](const Triple& triple) {
                        std::cout << triple_to_ntriples(triple);
                    });

parser.feed(chunk_a);
parser.feed(chunk_b);
parser.finish();

// catch (const ParseError& e) { e.offset; e.line; e.column; e.what(); }
```

`StreamParser` 不保存回调未消费的三元组；调用方需要长期保留时应自行复制。公开头文件
位于 `include/turtle_stream/turtle.hpp`，核心实现位于 `src/turtle.cpp`，CLI 位于
`src/main.cpp`。

## 性能与内存

在本机 AMD Ryzen 7 9700X、g++ 13.3、`-std=c++17 -O3` 下，正式基准
（`artifacts/benchmark-report.json`，最小 count sink）的 5 轮中位吞吐为
**115.3 MiB/s = 120.9 MB/s 十进制**，多次运行约在 121–123 MB/s，高于
80 MB/s 门限；负载包含前缀、语言标签、多行转义、数值和集合展开，共
17,879,807 个三元组。基准记录的最大单语句工作区峰值为 169 字节（生成负载
的语句规模），RSS 主要来自基准自身持有的 256 MiB 输入。CLI 使用 1 MiB
批量缓冲和直接 N-Triples 追加；在约 96 MiB 合成文件上端到端输出到
`/dev/null` 也达到约 96 MB/s 十进制。

解析器自身的热状态不随三元组数量增长：每条语句解析完成后即可释放该语句的临时
字符串和三元组；跨语句保留的只有当前块尾/未完成语句、当前前缀与基址表，以及显式
空白标签的身份映射。

## 目录

```text
include/turtle_stream/turtle.hpp   公开 API 与术语模型
src/turtle.cpp                     分帧、URI、Turtle 文法和序列化
src/main.cpp                       流式 CLI
tests/test_turtle.cpp              正确性/分块等价/错误位置/资源身份测试
bench/bench_turtle.cpp             吞吐与 JSON 门限基准
scripts/official_diff.py           可选 W3C 黄金 .nt 图差分
examples/sample.ttl                覆盖主要特性的示例
run_tests.sh                       一键构建、测试、Sanitizer 和基准
artifacts/                         测试日志与基准 JSON
```
