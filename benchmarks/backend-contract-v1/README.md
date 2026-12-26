# 后端实验准备包

这里保留了 35 份独立输入、122 道固定问题和 15 组修改对照，供验证后端使用。
预期文件记录语义推导，实测结果由测试或复验产生。作者提交格式见[手册](../../MANUAL.md)。

阅读顺序：先看下面的例子，再看 [完整语义与证据合同](SEMANTICS.md)。
[suite.json](suite.json) 列出所有输入与对照，[expectations.json](expectations.json) 单独保存预期及原因。
适配器只读输入及语义合同，不读期望文件。

| 想核对的直觉 | 输入对照 | 固定问题的预期 |
|---|---|---|
| 登记名字不替作者决定角色 | [登记贝拉](inputs/heir-bella.json) → [明确采用](inputs/heir-chosen.json) | “贝拉必然继承”从否变是 |
| 检查范围影响结论 | [最多三人](inputs/heir-bella.json) / [最多两人](inputs/heir-two-bound.json) | 两人范围里贝拉必继承，不能推广到不限规模 |
| 改掉原因后答案应变化 | [消耗钥匙](inputs/key-consume.json) → [只改效果为保留](inputs/key-preserve-effect.json) | “开门后仍持钥匙的记录可补全”从否变是；连续开两次仍不行 |
| 允许改变和实际改变不同 | [保持钥匙](inputs/key-preserve.json) / [钥匙后态未定](inputs/key-release.json) | 后者允许保留或失去两种结果 |
| 一步结束仍算三步内到达 | [无等待的终止场景](inputs/key-terminal.json) | 三步内开门为是，第三步的问题无合法历史 |
| 同一分支内共同成立 | [红金／蓝银](inputs/branches-paired.json) → [新增金签要求](inputs/branches-gold.json) → [撤去单签约束](inputs/branches-two-tokens.json) | 蓝室可达：是 → 否 → 是 |
| 派生、信念、可选数值与共享 | [祖先](inputs/ancestor-chain.json)、[信念](inputs/belief-broken.json)、[库存区间](inputs/grain-range.json)、[模块合并](inputs/modules-merged.json) | 分别检查闭包、真假分离、未定值与组合冲突 |
| 缺口必须保留 | [不完整行动清单](inputs/boundary-open-actions.json)、[缺时间](inputs/boundary-missing-time.json)、[嵌套引用](inputs/boundary-nested-belief.json) | 明确未支持／输入错误，不悄悄削弱问题 |

只校验材料和协议，不运行求解器：

```bash
uv run scripts/check_backend_contract.py
uv run scripts/check_backend_contract.py --result-schema
uv run scripts/check_backend_contract.py --witness-schema
```

已有运行档案时，可以用 `--results <run/results.json>` 检查哈希、缺题、证据文件及结果形状。
脚本会把题目不变性、范围不变性、答案字段互相冲突、空上下文的空泛必然、证据缺失等问题报出来。
它不验证公式或证明，输出的答案匹配数仍带 `unverified`。

本包 v1 的输入、语义及期望由清单哈希固定；运行报告还要绑定清单哈希。
以后改变语义或订正预期，应形成新版本并说明原因，不能为了匹配某后端的输出回写本版。
