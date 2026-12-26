# 参与 Ifwood · 若木

欢迎带来一个具体的世界难题。先写下你想保留的设定，再给出在什么条件下，哪个问题应该得到怎样的答案。若报告问题，只需附上可以分享的最小虚构例子、运行命令、检查范围、实际结果和预期。欢迎中英文。

本项目采用 [Apache License 2.0](LICENSE)。提交代码、文档或虚构世界示例前，请确认你有权贡献这些内容，并保留适用的第三方署名和许可说明。

## 本地检查

在仓库根目录使用 Python 3.12 和 uv。测试会在本地替代部分系统级进程管理。实际复跑行动、定义和引用问题时，还需要 Linux cgroup v2 和可用的 systemd 用户服务。

```bash
uv sync --locked --python 3.12 --extra dev
uv run ruff check .
uv run pytest -q
uv run python examples/last_ferry.py
```

测试使用临时库。不要把自己的世界、SQL、密钥、模型会话或完整运行记录放进提交或问题报告。提交前用 `git diff --cached` 核对实际内容。即使文件已被忽略，也要检查复制进文档的摘录。

## 预览项目网站

修改 [网站](website/)、[作者手册](MANUAL.md) 或渡船示例后，在仓库根目录运行下面的命令。

```bash
uv run --locked python -m pytest -q website
uv run --locked python -m website.build
uv run --locked python -m http.server 8000 --bind 127.0.0.1 --directory build/pages
```

打开 [本地预览](http://127.0.0.1:8000/)。首页的命令来自 README，手册从 `MANUAL.md` 生成。构建时若木在临时库中检查六种渡船选择，网页只展示相应的结论和解释。修改后重新构建并刷新即可。

主仓库的 `main` 通过 CI 后，GitHub Pages 只部署 `build/pages/`。构建产物不需要提交。

## 找到改动的位置

| 想了解的行为 | 代码 |
|---|---|
| 输入结构与限制 | [模型](src/pcw/models.py) |
| 世界、候选、查询与接纳 | [服务](src/pcw/service.py) 和 [持久化](src/pcw/repository/db.py) |
| 有限静态解释 | [静态检查](src/pcw/logic/checker.py) |
| 定义、引用和有限历史 | [历史转换](src/pcw/logic/history.py) 和 [受限求解](src/pcw/formal/supervisor.py) |
| 预设、命令行和本地 API | [预设](src/pcw/presets.py) · [命令行](src/pcw/cli/main.py) · [API](src/pcw/app.py) |

请保持初始世界为空。特定世界的领域、常识和数值由作者显式提供。CLI 与 API 都通过 `PCWService` 操作，安装后的应用应能独立于实验脚本运行。

## 如何让别人复查

行为变化请配上回归测试，更新[作者手册](MANUAL.md)中受影响的部分。涉及结论时，说明同一问题在相同前提和预算下怎样变化。解释某项设定为什么重要时，可以去掉它，再问一次，核对剩余前提仍然可满足。保留未完成、条件无解与回答为否的区别。

```bash
run_dir=$(mktemp -d)
uv run pcw audit-static --output "$run_dir/static/results.json"
```

涉及行动、定义或引用时，选择相关入口，给每次运行一个新目录。输出含输入与证据，分享前请先筛选。

```bash
uv run python scripts/audit_dynamic_flow.py --output "$run_dir/dynamic"
uv run python scripts/audit_definition_flow.py --output "$run_dir/definitions"
uv run python scripts/audit_quotation_flow.py --output "$run_dir/quotations"
```

实验输入与应用提交格式有所不同，详见[后端对照说明](benchmarks/README.md)。
