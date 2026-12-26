# 后端手工映射校准

本目录把[首轮计划](../backend-pilot-v1.json)指定的九份完整输入分别手工编码为
FO(·)/IDP-Z3 与直接 SMT/Z3。它用于核对表达语义和适配成本；不是生产适配器，
不计自动翻译覆盖率，也不测试模型掌握语言的程度。

`manual-models.json` 绑定每份原始输入的规范哈希。编码器只接受这些原件及声明过的
一致改名副本，遇到其他输入直接失败，不按世界名称猜测它的含义。
原始共用套件和预期保持冻结。

## 安装及运行

应用环境只需要原有开发依赖。实验依赖安装在两个独立环境中，均锁定 Z3 4.11.2.0，
IDP 路线使用 idp-engine 0.12.1；锁文件包含下载哈希。Python 使用 3.12。

```bash
uv venv .pcw/backend-env/idp --python 3.12
uv pip sync --python .pcw/backend-env/idp/bin/python --require-hashes benchmarks/backend-calibration/idp.lock
uv venv .pcw/backend-env/smt --python 3.12
uv pip sync --python .pcw/backend-env/smt/bin/python --require-hashes benchmarks/backend-calibration/smt.lock
uv run scripts/run_backend_calibration.py --output .pcw/calibration-work/my-new-run
```

输出目录必须不存在。需要 Linux cgroup v2 和可用的 systemd 用户服务管理器；预检失败就停止。
实际运行逐题串行，每题独立进程，整个进程组最多 30 秒、2048 MiB、1 CPU 配额；禁用交换空间。
原语义复核另有相同配额。计时包含进程启动、导入、解析、全部对象范围／历史长度子问题、解码及保存，
还包含服务管理器的调度开销。这里只做一次正确性试验，不据此排名性能。

每条路线运行原始 41 题和一致改名的 41 题。所有选中快照的问题都会记录，错误和超限不能跳过。
运行器最终检查返回封装及文件哈希，并对比设计预期、有限参考枚举和改名前后答案。
`summary.json` 的 `passed` 需要这三项都满足；仅封装检查成功不表示语义正确。

## 证据与复核边界

- `original/{idp,smt}/results.json`：原件结果；`alpha/`：改名结果；二者分开记账。
- 每题目录保存后端输入、源码符号映射、底层 SMT、模型、统一见证、排除子问题和运行日志。
- `verification.json`：从原输入读事实、约束、动作和定义，复核完整见证并枚举本轮小范围。
  静态继承人子集还调用未修改的应用参考检查器。复核器不导入后端编码器或手工世界配置。
- `comparisons.json`：三组原始因果对照和单列人数范围对照；`preflight/`：实际超时与聚合内存终止。
- `reproduction/`、`environment.json`、`source-hashes.json`：源码、原套件、锁文件、版本及运行绑定。

IDP 使用原生类型、约束与正递归定义；时间、动作、保持规律和查询范围仍由 PCW 编排。
SMT 直接路线显式编码这些条件，并为祖先关系展开有界路径闭包。
共同的对象范围、表达式解析及结论协议属于共享可信代码；这不是完全独立实现的形式化证明。
两条路线共用 Z3，不能当作不同求解器互证。

排除结论保存可重放的子问题及 `unsat` 返回，即使有限枚举吻合，也不标成通用证明证书。
见证的 `independently_checked` 只表示独立于后端翻译、按原输入复核，并不表示验证器本身经过形式证明。
复核器只覆盖本轮布尔关系、有限历史和静态正定义片段。
