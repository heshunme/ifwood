# Ifwood · 若木

**种下一个「若」，看世界如何生长。**

*Plant an if. See what follows.*

若木是一款在本地运行的架空世界构建工具。它能帮作者和 AI 助手检查一段剧情能否成立、某个结局是否已经注定。

Ifwood is a local worldbuilding toolkit for writers and AI agents. Change a rule and ask what **can** happen, what **must** follow, and what is still yours to decide.

[在线体验末班渡船](https://heshunme.github.io/ifwood/#ferry) · [阅读作者手册](https://heshunme.github.io/ifwood/manual.html)

## 若木怎样区分「可能」和「必然」？

先写下这个世界的规则，再试着添一段剧情。你可以自己把两者整理成若木能检查的条目，也可以请 AI 助手代劳。

若木会按这些规则检查你写的情节是否**可能**发生、你关心的后果是否**必然**出现。改一条规则再问，原本注定的结局也许就有了转机。

让我们从一座小小的港口开始。末班渡船就要开了，港口的名册上只有阿禾和云舟。

你定下**三条规则**。今夜恰好一人上船。至少得有一人守灯。上船的人没法守灯。

这一稿，你写下「阿禾上船」。**你选定了乘客，是不是也选定了守灯的人？**

| 你问的问题 | 若木的回答 |
|---|---|
| 写下这句话之前，阿禾和云舟各自有机会上船吗？ | 各自可以，但不能一起走。 |
| 阿禾上船了。如果港口只有这两个人，云舟一定要留下守灯吗？ | 是。 |
| 名册不变。如果港口还可能有一位没登记的人，云舟一定得守灯吗？ | 不一定。第三个人可以守灯。 |
| 重读选乘客之前的版本，仍然只考虑两人，云舟一定守灯吗？ | 不一定。那时云舟也能上船。 |

「若木」之名取自[《山海经·大荒北经》](https://zh.wikisource.org/zh-hans/大荒北經)。在 Ifwood 里，「若」是作者写下的假设，「木」是从中长出的世界。

港口只有两个人时，从一张船票就能**推衍**出谁得守灯。给名册外的人留个位置，同一张船票又能**衍生**出不同的故事。

## 跑一遍末班渡船

若木从一个空白世界开始。示例里已经用代码写好了港口的规则和「阿禾上船」这个事实。你可以直接运行，看看选定乘客前后，若木的回答有什么变化。

在项目根目录使用 [uv](https://docs.astral.sh/uv/) 和 Python 3.12。首次安装需要下载依赖。下面的例子不调用模型，无需 API 密钥或后台服务。

```bash
uv sync --locked --python 3.12
uv run python examples/last_ferry.py
uv run python examples/last_ferry.py --passenger 云舟
```

[这个例子](examples/last_ferry.py)每次都建一份临时库，运行结束后自动清理。换掉上船的人，观察谁必须守灯。再试着从 `rules()` 里拿掉“不能分身”这条约束，看看两人范围下的答案怎么变。

如果本机使用不同的 uv 镜像，提示锁文件需要更新，可在能访问 PyPI 的环境里用 `uv --no-config sync --locked --python 3.12` 安装，运行时同样将 `uv run` 换成 `uv --no-config run --locked`。

## 留下一份能继续写的世界

若木的命令行工具叫 `pcw`。下面用它创建一个王国。首次运行时，请选一个新的世界名和输出目录。

```bash
uv run pcw preset kingdom existence --output .pcw/kingdom/first.json
uv run pcw submit kingdom .pcw/kingdom/first.json
uv run pcw accept kingdom --latest
uv run pcw show kingdom
```

1. 打开输入文件，读自然语言原文和对应的形式条目。在这个王国里，你只写下了阿岚至少有一位不同于本人的继承人。
2. 查看候选。若木能找到一位未登记的继承人。这个例子只说明设定可以成立。
3. 用 `accept` 接纳条目。看正式版本，继承人仍然没有名字。多人协作时用 `--candidate` 指明已审阅的候选。

[作者手册](MANUAL.md#首次体验)从头演示加入人物、比较范围、提出冲突、接受修改和重读旧版本。手册另用一套世界名，可独立操作。

| 想写什么 | 从哪里开始 |
|---|---|
| 钥匙能用几次，行动会改变哪些状态 | [行动与历史](MANUAL.md#动态体验钥匙与关联分支) |
| 一座桥断了，还能从另一条路到达吗 | [道路与递归定义](MANUAL.md#派生体验道路变化与连通结论) |
| 一个人相信的事与事实不同 | [陈述与信念](MANUAL.md#信念体验现实变化与明确改信) |
| 自己编写设定或接入 agent | [输入格式](MANUAL.md#写自己的输入) · [命令与本地 API](MANUAL.md#存储命令与-api) |

## 怎样读结果

若木采用 **Proof-Carrying Worldbuilding（PCW）** 的方法，灵感来自 Proof-Carrying Code。每份候选修改都带着一份检查报告。你可以回看当时采用的规则、假设和范围，查看例子或反例，也能看到哪些问题还没有算完。

- **可能**需要一份符合条件的解释。**必然**还需要原条件有解，并且在给定范围内排除反例。
- 回答会随对象上限、行动步数和假设而改变。没有完成计算、检查范围不足、原条件无解和回答为否是不同的结果。
- 只检查显式提交的形式条目。叙述中的暗示不会自动变成规则。查询产生的见证也不会自动写成剧情。
- 普通静态问题走有限枚举。定义、引用和历史问题使用 IDP-Z3，需要 Linux cgroup v2 与可用的 systemd 用户服务。环境不满足时会报告未完成。详见[结果和证据](MANUAL.md#读取程序结果)。
- 适合小世界和局部问题。对象或步数增加会快速扩大搜索范围。没有通用的无界证明保证。

## 数据与开发

Ifwood 的 Python 发行包名为 `proof-carrying-worldbuilding`，命令和导入名都是 `pcw`。

默认数据库在 `.pcw/worlds.sqlite3`。换库使用全局参数 `--database` 或 `PCW_DATABASE_PATH`。世界库、备份和证据可能包含完整作品，请单独保管。运行 `uv run pcw serve` 可启动本地 JSON API，默认仅监听 `127.0.0.1:8000`。作者标识是操作记录，服务不提供身份认证。

```bash
uv sync --locked --python 3.12 --extra dev
uv run ruff check .
uv run pytest -q
```

程序入口为 [PCWService](src/pcw/service.py)。测试使用临时数据库和固定输入。了解[如何贡献](CONTRIBUTING.md)和[后端对照](benchmarks/README.md)。

## 许可

本项目采用 [Apache License 2.0](LICENSE)（`Apache-2.0`）。外部依赖使用各自的许可。
