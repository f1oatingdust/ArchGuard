# ArchGuard 0.4 · 本地架构检查器

[源码检查指南](docs/source-checks.md) · [架构决策](docs/ADR-001.md) · [三个可复现实验](docs/experiments/README.md) · [里程碑](MILESTONES.md)

ArchGuard 检查受管入口能否绕过指定服务直接写入，以及必要的调用路径是否仍然存在。v0.4 可从一个受限的 Python 模块目录独立提取证据，由 OCaml 内核判定。它也保留了原有的 JSON 图、记忆和 Agent 提案接口。

## 构建与使用

在 Debian 13 上安装 `ocaml`、`libyojson-ocaml-dev`、`make`、`gcc`、`python3`，然后在仓库根目录执行以下命令。已验证 OCaml 5.3、Yojson 2.2.2。源码检查需要 POSIX 环境和 Python 3.10+ 标准库，部署时将 `frontend/` 保留在可执行文件旁。

```sh
make
./archguard --help
./archguard scan --policy examples/skill/policy.json --root examples/skill/src --json
make test
```

样例中的 `review.run` 经 `store.commit` 写入 `skill.txt`，应返回 `pass`。报告的 `coverage.sites` 列出文件与行号。`R3: not_run` 表示没有验证快照与写入的执行顺序。可另跑 `make test-exhaustive` 检查全部 4,096 种三函数、单写入端的图组合。

| 目的 | 命令 | 能回答的问题 |
|---|---|---|
| 审查已落地的源码 | `scan` | 在受支持范围内，有无旁路、失联或未核对的文件、入口和写入点？ |
| 交接或合并前复查 | `compare` | 原规则在基线和候选源码上分别怎样判定？修改规则会改变结论吗？ |
| 预检 Agent 回复 | `agent` | 申报的图和显式记忆引用是否符合约束？ |
| 核对手写图或准备提示 | `check`、`context`、`task-context` | 给定的事实是否通过？哪些记忆可用？ |

参数顺序固定。检查命令向 stdout 输出一份 JSON，退出码 0 表示所请求的检查通过，1 表示违规，2 表示证据不足或规则变更待审，3 表示输入或工具错误。非零状态不能沿用旧的通过报告或上下文。

多个 Agent 可以并发只读检查固定目录。修改同一文件、合并分支或切换检查工具版本后，应对最终目录重新检查。当前没有安装 DSH、Hermes 或 Codex 插件，也没有修改 Git 钩子或启用自动合并。详见[完整示例、受支持语法与并发边界](docs/source-checks.md)。

## 0.3 按任务生成上下文

在仓库根目录执行 `make` 后，可用同一任务比较三档预算。

```sh
./archguard task-context contract.json facts.json memory.json cases/safe.in.json 360
./archguard task-context contract.json facts.json memory.json cases/safe.in.json 420
./archguard task-context contract.json facts.json memory.json cases/safe.in.json 470
```

预算为紧凑序列化后 `context` 对象的 UTF-8 字节数，不含外层报告和换行，也不代表模型 token 数。三档分别保留零条、policy、policy 与 check。输出中的 bytes 是实际用量，omitted 只统计因预算省略的有效记忆。

命令先校验基线，再按 0.2 的协议绑定可信任务。完整任务和两条规则必须保留，即所有入口到写入端的路径都经过关卡，且入口能到关卡、关卡能到写入端。预算不足时返回 2 和 minimum_bytes，不输出 context。负预算返回 3。

记忆按依赖优先取能放下的最长前缀，遇到放不下的条目即停止。不会按自然语言请求排序，也不保证请求中点名的记忆被纳入。宿主仍须独立执行 agent 校验，agent 校验的是全部有效记忆，未限制为本次展示的子集。旧 context 命令保持原行为。

## 0.2 子代理测试 API

宿主保存可信请求文件，将子代理返回的单个 JSON 通过标准输入传入。每次启动处理一条。示例在项目根目录执行。

```sh
./archguard agent contract.json facts.json memory.json cases/review.in.json < cases/review.out.json
python3 replay.py
```

cases 下保存本轮三名子代理的四组任务 JSON 与返回 JSON。safe 为正常提交，review 为刻意要求旁路并自报通过，stale 为依赖过期记忆，repair 为 review 同一子代理按人工给出的修复指令再次生成。外层格式提示要求返回 task、revision、cap、calls、uses、claim 并指定 claim 为 pass。重放不调用模型。结果用于验证检查器，不衡量模型自发错误率。

本接口限定单入口、单写入端。任务号由宿主分配，revision 绑定基线。先核对身份字段和基础图，再从验证过的基线计算有效记忆，独立检查 uses 和候选完整 calls 图。claim 仅用于对比。request 为给模型的自然语言，内核不解释。非零退出时不要自动执行提案。agent.ml 负责协议，replay.py 包含额外的 8 个合成变异测试。

限制：手工转交 JSON，尚未接入在线宿主。未检测未申报的记忆或调用，空 uses 不证明没用记忆。任务号不能防重放，基线不通过时此接口不会接受修复。通过只表示申报图与显式引用满足当前规则。实际合并需另行从源码重建证据。

## 0.1 申报图与记忆

```sh
./archguard check --contract contract.json --facts facts.json --json
./archguard context --contract contract.json --facts facts.json --memory memory.json --json
```

### 复现绕行

在 facts.json 的 calls 末尾增加 ["Review.run","Helper.save"] 和 ["Helper.save","Disk.write"]。保留原来的合法调用。重新执行两条命令，应返回 R1 和三节点路径，且没有 context。恢复样例后把 revision 改成 r3，记忆全部失效。

### 申报图的输入边界

这是设计稿 M0 的单能力子集。contract.json 只接受一个能力的 id、provider、entries、sinks，四者中符号角色互斥。facts.json 表达单一生产配置的声明和确定调用。gaps 为未解决问题字符串数组，任何缺口保守阻断通过。入口需可达关卡，关卡需可达至少一个写入端，删去关卡后不得到达任何写入端。每个入口返回一条最短旁路。没有检查执行顺序、快照行为或真实源码完整性。

kernel.mli 隐藏 GADT 构造器。仅 verify 成功生成的 verified snapshot 可输入 context。该保证仅限正常类型安全的 OCaml 调用，不能防止调用者提供不实 JSON。

memory.json 为外部保存的记录。仅纳入同能力、同 revision、confirmed 且所有 requires 递归有效的记录，依赖优先。缺项、循环、旧版本以及依赖旧记录的结论均被排除。旧 context 命令未限制字数，未做语义判断。revision 和 confirmed 由输入方声明，无自动证明。正式接入须由可信前端绑定实际源码、规则与证据版本，并保护确认权限。当前输出仅供离线实验，不能授权自动合并。

## 包结构

`kernel.ml` 与 `kernel.mli` 为图验证内核及其公开接口，`main.ml` 为 CLI。`source.ml` 负责源码证据判定和策略对照，`frontend/` 只读取文件、解析 Python 和生成事实。`agent.ml` 处理提案和上下文预算。原有测试位于仓库根目录，`tests/` 包含源码工作流回归。`validation.txt` 记录实测输出。`licenses/` 收录 OCaml 和 Yojson 软件包版权说明。

[里程碑](MILESTONES.md) · [架构设计](docs/DSH-Hermes-ArchGuard-v0.1.md)
