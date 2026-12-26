# 结构化世界输入的确定性转换实验

转换器读取[共用实验合同](../backend-contract-v1/SEMANTICS.md)的结构化快照，检查声明、
类型、变量绑定、时间作用域和行动清单，再生成 FO(·)/IDP-Z3 或直接 SMT/Z3 约束。
它没有案例名分支，不读取设计预期或手工世界配置，不调用大语言模型。

本 profile 支持有限对象域、静态／基础布尔关系、部分／完整表、布尔公式和对象量词、
离散行动、明确的可变位置、关联后果及有限历史查询。事实和约束只涉及静态关系时可省略时间；
涉及基础状态时必须有明确时间上下文。类型域允许为空；命名对象始终存在且互异。
现在也支持类型化的正递归定义，以及静态或逐状态的非递归等价定义。互递归按依赖分组，
递归分量内必须单调；否定递归、递归等价和递归的恰一量词明确拒绝。派生位置不参与保持，
也不能写入 `modifies`；对它的附加条件使用公式约束。
引用现在可绑定已声明的陈述对象，正文限具体静态基础关系调用或其单层否定。绑定不产生真值
断言，也不按正文相同合并对象；嵌套引用、定义引用和未确定时间位置的状态引用不在此片段内。
“相信／声称”按作者声明的普通关系处理，无自动真实性、信念一致性、逻辑全知或现实同步。
定性关系复用普通约束，不补总序或数值。局部整数使用对象参数到数学整数的基础状态全函数，
支持常量、减法及比较，沿用明确的可变位置与保持条件；单位标签保留但不做换算。
静态模块支持局部身份、公开符号、显式导入与版本绑定；所有列出的模块共同生效，导出只控制
外部引用。当前模块片段不含动态、定义或整数构造，数值与递归混合也不在已核验范围内。

本目录的工具与应用共用 `src/pcw/formal/` 的编译和核验实现。
应用支持布尔状态、行动、定义和陈述引用，整数和跨模块组合仍限于这里的实验。
这些 JSON 文件是固定的实验输入。使用 `pcw submit` 时请按[作者输入格式](../../MANUAL.md#写自己的输入)准备文件。

## 运行

使用[前轮的两个锁定环境](../backend-calibration/README.md#安装及运行)：Python 3.12、
IDP 0.12.1、两路均使用 Z3 Python 包 4.11.2.0。运行器在启动时核对后端版本。

```bash
uv run scripts/run_backend_automatic.py --output .pcw/automatic-work/my-new-run --challenge-suite benchmarks/backend-automatic/challenges
```

输出目录必须不存在。需要 Linux cgroup v2 和可用的 systemd 用户服务管理器。
每个问题和每次原语义核验分别限 30 秒、2048 MiB、1 CPU 配额，串行执行，禁用交换空间。
先实测配额及终止行为，失败则停止；超时／超限不能变成“否”或“无解”。

运行器执行原始 22 份／83 题、对应的改名副本，以及可选的额外组合。
原始核心 80 题和三题边界诊断分别统计；改名和额外组合不抬高原始覆盖率。
该默认命令下，扩展组 39 题保留 `not_run`；前轮六道手工递归题不计入自动转换成绩。

加入递归／派生定义的九题及新增补充组合：

```bash
uv run scripts/run_backend_automatic.py --include-definitions --output .pcw/definition-work/my-new-run --challenge-suite benchmarks/backend-automatic/definition-challenges
```

此时原始选择为 80 道核心语义题、三道边界诊断、九道定义扩展题，另跑完整改名副本。
扩展剩余十份／30 题保持 `not_run`。补充套件保留原有 30 题，并单列十份／31 道定义组合；
补充成绩不扩大原套件覆盖率。开关只选择测量题目，编译器能力不依赖它或案例名。

进一步加入信念引用与定性关系：

```bash
uv run scripts/run_backend_automatic.py --include-definitions --include-beliefs-order --output .pcw/belief-work/my-new-run --challenge-suite benchmarks/backend-automatic/belief-challenges
```

这选择原核心 80 题、三道边界诊断、九道定义题与 14 道引用／定性题，以及对应的 106 道改名题。
剩余七份／16 道局部整数与模块题保持 `not_run`。新补充套件在既有 61 题外增加 12 份／38 题，
总计 32 份／99 题。原输入与预期均保持冻结，补充题不扩大原套件分母。

全量加入局部整数与模块作用域：

```bash
uv run scripts/run_backend_automatic.py --all-extensions --output .pcw/final-backend-work/my-new-run --challenge-suite benchmarks/backend-automatic/final-challenges
```

该命令选择全部 35 份／122 题：80 道核心语义、39 道扩展语义与三道边界诊断，另跑对应的
122 道改名题。`final-challenges` 保留既有 99 题，再加入 13 份／38 道整数及模块补充题，
合计 45 份／137 题。以上较早的命令仍只选择各自的测量分组；`not_run` 只描述该次选择。

可以用单题入口处理另一份符合本 profile 的完整输入，不要求出现在套件中：

```bash
uv run --no-project --python .pcw/backend-env/idp/bin/python scripts/backend_automatic/worker.py --input /path/to/world.json --question 0 --route idp --output .pcw/automatic-work/new-question
uv run --no-project --python .pcw/backend-env/smt/bin/python scripts/backend_automatic/worker.py --input /path/to/world.json --question 0 --route verify --output .pcw/automatic-work/new-question
```

单题命令用于调试，没有外层 cgroup 监管；正式测量须通过运行器。核验只适合小范围，
不保证任意大输入能在预算内完成。`--question` 为从零开始的问题序号；首次输出使用新目录，
随后仅对同一份原输入执行 `verify`。不要把输出指向历史归档。

## 源码与证据

- `scripts/backend_automatic/contract.py`：共享包 `src/pcw/formal/contract.py` 的实验入口，严格
  结构与类型检查，输出带源位置的表达式树。以下编译／核验脚本同样指向共享包实现。
- `encoding.py`：共享的世界／行动转换，以及两种表达生成器。IDP 保留原生类型和公式内量词；
  SMT 直接展开有限布尔位置。逐个已绑定行动产生保持条件，不从效果反推可变范围。
- `worker.py`：每题的对象范围／历史长度搜索、完整见证解码和原输入核验。
- `definitions.py`：定义依赖与正性检查；IDP 原生归纳块，或 SMT 从空关系迭代到充分界限。
  界限按该递归分量的具体派生位置数量计算；不是按对象数猜测闭包深度。
- `modules.py`：模块声明、依赖版本与可见性检查，生成限定身份并保留原始路径。
- `scripts/backend_calibration/integers.py`：不调用求解器的原输入整数差分约束核验；
  枚举对象／布尔／行动选择，用差分图负环检测处理数学整数，不枚举数值区间。
- `scripts/backend_calibration/modules.py`：独立读取原模块与作用域，核对编译器的展开和来源。
- `scripts/run_backend_automatic.py`：锁定版本、监管资源、保存全部问题、检查证据和统计。
- `challenges/`：额外十份／30 题的独立补充组合；生成源为 `scripts/backend_automatic/challenges.py`。
  预期在调用后端前写定，并单独保存；不是外部盲测或新的原始套件版本。
- `definition-challenges/`：前述组合的副本加定义补充题；生成源为 `definition_challenges.py`。
- `belief-challenges/`：保留前述组合，再加入引用身份、真假独立、显式更新与部分序组合；
  生成源为 `belief_challenges.py`。
- `final-challenges/`：保留前述组合，再加入无界／负数／大整数、数值分支与保持、模块私有
  约束和身份组合；生成源为 `final_challenges.py`。

每个子问题保存 `source-map.json`、`assertions.json`、后端输入和模型；结果文件链接完整见证、
排除记录及 `verification.json`。错误保留原输入、具体路径和原因。
核验器从原输入执行条件及穷举，不根据已生成的后端公式判断见证正确。
引用的对象、关系、参数与正负极性另行从原输入读取，逐份核对来源映射，避免把引用元数据丢失
伪装成支持。引用本身不需要增加布尔求解条件；这不等于可以丢弃它的含义。
整数见证必须覆盖全部函数位置，值为精确整数；单位标签与模块版本／来源另行核对。
整数原输入核验限差分约束；不支持一般线性组合、优化或数值与递归定义混合。
摘要的 `source_reference_matches` 统计通过原输入核验的问题数；整数核验中的分支计数
不是整数解释总数，`bounds.objects` 也不限制整数取值。
当前静态应用作为额外参考，适用范围和状态格式的差异显式记录在核验报告中。

共享表达式解析、域枚举和世界转换仍是可信代码；两个后端共用 Z3，不能算独立求解器互证。
排除记录仍只标为可重放，没有通用证明证书。结果中的 `deterministic` 指运行时由固定代码转换；
这些代码由 AI 助手编写。转换每份输入时不调用模型。
