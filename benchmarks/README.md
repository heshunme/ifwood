# 后端对照

这里保存固定问题和期望，用于检验求解器和翻译过程。写自己的世界请从[作者手册](../MANUAL.md)开始。部分实验包含整数和模块等探索性输入，应用的提交格式以 [models.py](../src/pcw/models.py) 为准。

| 用途 | 入口 |
|---|---|
| 读一对只相差一条设定的题，了解哪些结论应该改变 | [共用问题与预期](backend-contract-v1/README.md) |
| 对照同一问题的手工编码 | [手工映射](backend-calibration/README.md) |
| 运行自动转换和补充问题 | [自动转换](backend-automatic/README.md) |

在项目根目录运行以下命令，可以检查五份清单的结构与文件哈希。可单独运行第一条。后四组有重复问题，不能将五组相加作为独立覆盖率。

```bash
uv run python scripts/check_backend_contract.py
for suite in benchmarks/backend-automatic/*challenges
do
  uv run python scripts/check_backend_contract.py --suite "$suite"
done
```

检查清单不会运行求解器，也不会证明期望答案。IDP-Z3 和直接 SMT 路线都使用 Z3，读结果时请分别看后端一致性和按原输入复核见证的结果。

## 关于清单版本

本版整理了五份相同的 [SEMANTICS.md](backend-contract-v1/SEMANTICS.md) 中的资料路径，移除了指向仓库外材料的链接。输入、问题、期望和约束保持原样。语义文档的文件哈希随之变化，清单和[校准计划](backend-pilot-v1.json)已同步。运行记录应绑定实际使用的清单，不能跨清单复用旧结果。
