# jclassstream — 流式 Java Class 解析器

零第三方依赖的 Go 1.23+ 实现，单遍流式读取 Java `.class` 文件。解析器不把整个文件读入内存，不做二次扫描；常量池直接按索引访问，属性按声明长度定界，未知属性只记录元数据并精确跳过载荷，因此不会破坏后续字段、方法或类属性结构。

## 硬要求对照

| 题目要求 | 实现与验证 |
| --- | --- |
| 流式读取常量和属性 | `Reader` 使用固定 64 KiB 缓冲和绝对偏移；`ParseReader(io.Reader)` / `ParseFile(path)` 均为单遍解析。 |
| 跨包魔数与任意分片等价 | `0xCAFEBABE` 在流首按绝对偏移校验；测试用 1/2/3/5/7/16/64/257/4096/65536 字节块和 40 组随机切点喂入，规范化 JSON 与整块解析完全一致。 |
| 完整常量池引用 | 支持 tag 1、3、4、5、6、7、8、9、10、11、12、15、16、17、18、19、20；正确处理 Long/Double 占两个槽、Modified UTF-8、前向引用和引用链。 |
| 类名与方法签名 | 输出 `class_name`、`super_class_name`、接口、字段描述符、方法 JVM descriptor、解析后的 Java 签名和 `Signature` 泛型签名。 |
| 嵌套 attribute | 递归解析 `Code.attributes` 与 `Record.components[].attributes`；Code 内继续解析异常表、字节码 CP 操作数、`LineNumberTable`、`LocalVariableTable`、`LocalVariableTypeTable`、`StackMapTable` 等。 |
| 未知 attribute 不破坏后续结构 | 每个属性先读 `attribute_name_index` 和 `attribute_length`，再以长度建立有界 section；未知属性保留名称、偏移、长度并按长度消费。富样本故意把未知属性放在已知属性之前和 Code 嵌套列表中。 |
| 长数组/长载荷 | 所有 `u2/u4` 计数和长度都做边界与溢出检查；32 MiB 未知属性样本和 64 MiB 基准样本可直接跳过；`tableswitch/lookupswitch` 按有符号范围和对齐规则扫描。 |
| 截断尾部与错误偏移 | `ParseError.Code/Offset` 为绝对偏移；EOF 截断的 `Offset` 等于已消费字节数（即截断输入长度）。测试覆盖 21 个切点，并验证逐字节分块错误码和偏移不变。 |
| 不猜测缺失常量 | 所有 CP 索引均校验范围和 tag；非法索引/类型返回 `invalid_constant_index` / `constant_kind_mismatch`，错误位置指向索引字段。 |
| 引用不错位 | 每条 `Reference` 记录 `offset/index/width/path/resolved`；测试和 27,913 个真实 JDK 类的可选语料检查都验证“偏移处编码值必须等于引用索引”。 |
| 吞吐 ≥ 100 MB/s | `TestLargeUnknownAttributeAndThroughputGate` 对 32 MiB 样本设 100 MB/s 门禁；`artifacts/benchmark-report.json` 中 64 MiB 长属性样本由仓库 CLI 复跑，最佳约 20,395 MB/s、中位约 16,960 MB/s（共享机器负载下会波动）。高密度常量池样本（20,000 个长 Utf8、约 18 MiB）全量解析约 783 MB/s。 |
| 工作集 ≤ 文件 1.2 倍 | 解析器不保留 Code 字节或未知属性载荷；`TestParserWorkingSetBelowFileRatio` 用 16 MiB 文件检查 GC 后存活堆低于 `1.2 × fileSize`。64 MiB 基准进程的 `rusage` 峰值 RSS 约 3.2 MiB，比例约 0.05。 |

## 一键验证

```bash
./run_tests.sh
```

脚本会执行 `gofmt` 检查、`go vet`、全部单元/门禁测试、构建四个 CLI、生成并解析富样本；若存在 `/tmp/jdk-classes-0119` 或设置了 `JCLASS_CORPUS_DIR`，还会运行真实 JDK 语料的引用偏移测试和批量解析。

也可以分步运行：

```bash
export PATH=/home/hj/go/bin:$PATH   # 若 PATH 中没有 go
go test ./... -count=1
go test . -run TestJDKCorpusReferenceOffsets -count=1 \
  -env JCLASS_CORPUS_DIR=/tmp/jdk-classes-0119
```

真实 JDK 21 语料证据：从 `/home/hj/tools/jdk21/lib/modules` 提取的 27,913 个 `.class`（134,716,485 字节，按文件长度求和）全部解析成功，0 panic；全部引用偏移校验通过。报告见 `artifacts/jdk-corpus-report.json`，完整一键日志见 `artifacts/run-tests.log`。

另外，250 组随机字节变异的 Go 测试和 2,612 个变异/截断文件的批量压测均未出现 panic；所有畸形路径返回带绝对偏移的 `ParseError`。

可用本机 JDK 编译额外 Java 夹具：

```bash
./scripts/build_java_fixture.sh
./bin/jclass build/java-fixtures/com/example/stream/RichExample.class
```

该 `javac -parameters` 样本的 9 个方法签名与 `javap -v` 清单一致，184 个常量引用偏移全部通过校验。

## CLI

```bash
# JSON 报告（默认输出到 stdout，解析错误仍输出部分报告并以退出码 2 返回）
./bin/jclass /path/to/Example.class

# 人类可读摘要；注意 Go flag 参数要放在文件路径之前
./bin/jclass --format=text /path/to/Example.class

# 生成测试夹具
./bin/classgen rich -out /tmp/rich.class
./bin/classgen large -bytes 67108864 -out /tmp/large.class
./bin/classgen dense -entries 20000 -out /tmp/dense.class

# 批量解析目录中的 .class
./bin/jclassbatch -dir /tmp/jdk-classes-0119 -max-errors 100 \
  -out artifacts/jdk-corpus-report.json

# 单文件性能/内存门禁
./bin/jclassbench -path /tmp/large.class -runs 5 \
  -out artifacts/benchmark-report.json
```

JSON 报告的核心字段：

- `magic_hex`、`minor_version`、`major_version`
- `class_name`、`super_class_name`、`interfaces`
- `constant_pool`：每个槽的 tag、偏移、原始字段和解析值；Long/Double 第二槽标记为 `placeholder`
- `fields` / `methods`：访问标志、名称、descriptor、Java 签名、泛型签名、属性和 Code 信息
- `attributes`：属性信封；未知属性带 `"unknown": true`
- `references`：所有显式 CP 使用点及其绝对偏移、路径、索引和解析结果
- `stats`：结构计数、未知属性数、嵌套属性数、字节码 CP 引用数
- `error`：首个 `ParseError`（成功时省略）

## Go API

```go
import jclass "github.com/jclassstream/jclass"

report, err := jclass.ParseFile("Example.class")
if err != nil {
    if pe, ok := jclass.AsParseError(err); ok {
        fmt.Printf("%s at %d: %s\n", pe.Code, pe.Offset, pe.Message)
    }
    // report 仍可能包含错误前已解析的类名、成员和引用。
}

fmt.Println(report.ClassName)
for _, method := range report.Methods {
    fmt.Println(method.JavaSignature, method.GenericSignature)
}
for _, ref := range report.References {
    fmt.Printf("%s @%d -> #%d %s\n", ref.Path, ref.Offset, ref.Index, ref.Resolved)
}
```

任意网络分片或自定义 `io.Reader` 都使用同一个入口：

```go
report, err := jclass.ParseReader(chunkedReader, jclass.DefaultOptions())
```

`ParseBytes(data)` 仅供测试和内存夹具使用；生产文件路径应使用 `ParseFile` 或 `ParseReader`。

## 解析范围与边界策略

- 常量池：完整解析所有 Java 21 已知 tag；UTF-8 使用 Modified UTF-8 解码，包括 NUL 的 `C0 80` 和补充字符的代理对编码。
- 类结构：magic/版本、CP、访问标志、`this_class`、`super_class`、接口、字段、方法、类属性和文件尾检查。
- 属性：`ConstantValue`、`Code`、`Exceptions`、`InnerClasses`、`EnclosingMethod`、`Signature`、`SourceFile`、`SourceDebugExtension`、`LineNumberTable`、`LocalVariableTable`、`LocalVariableTypeTable`、`StackMapTable`、`BootstrapMethods`、`MethodParameters`、模块相关属性、`NestHost/NestMembers`、`Record`、`PermittedSubclasses`、三类注解属性和 `AnnotationDefault`。
- Code：按 `code_length` 跳过/扫描字节数组，解析异常表和嵌套属性；字节码扫描提取 `ldc/ldc_w/ldc2_w`、字段/方法引用、`new`、`anewarray`、`checkcast`、`instanceof`、`multianewarray`、`invokeinterface`、`invokedynamic` 等 CP 操作数，并处理 switch 对齐和宽指令。
- StackMap：按现行 JVMS 支持 same、same_locals_1_stack_item、247 extended、248–250 chop、251 same extended、252–254 append、255 full。
- 错误恢复口径：解析器遇到第一个结构错误即停止当前文件并返回绝对偏移；属性长度边界保证某个已知属性内部越界时不会把后续结构误当成属性内容。未知属性按声明长度消费，是格式规定的定界方式，不是跳过结构检查。

## 目录

```text
errors.go                 稳定错误码与绝对偏移 ParseError
reader.go                 固定缓冲流式大端读取器和属性 Section 边界
utf8.go                   Modified UTF-8 解码
model.go                  Report/Constant/Reference/Member/Attribute 模型
constant.go               常量池解析、索引校验和引用解析
descriptor.go             JVM descriptor 与 Java 签名转换
parser.go                 ClassFile 单遍主流程、成员解析和文件入口
attributes.go             属性信封及常用属性/数组/模块/Record 解析
code.go                   Code 边界、异常表、嵌套属性和字节码 CP 扫描
stackmap.go               StackMapTable 帧与 verification type
annotations.go            注解、element_value 和类型注解
classgen/                 零依赖确定性 class 夹具生成器（rich/large/dense）
cmd/jclass/               JSON/text CLI
cmd/classgen/             测试 class 生成 CLI
cmd/jclassbatch/          目录语料批量解析
cmd/jclassbench/          单文件吞吐/RSS 门禁
*_test.go                 模型、分块等价、截断、变异、语料偏移和性能/内存测试
testdata/java/            可选 javac 真实 Java 夹具源码
artifacts/                验证报告与日志（大二进制夹具不入库）
run_tests.sh              一键验证
scripts/build_java_fixture.sh
```

## 环境

- Go 1.23+（开发环境为 `/home/hj/go/bin/go`，`run_tests.sh` 会自动回退查找）
- 无第三方 Go 依赖
- 可选 JDK 21：用于 `scripts/build_java_fixture.sh` 和提取 JDK 语料；脚本会查找 PATH 中的 `javac` 或 `/home/hj/tools/jdk21/bin/javac`
