# ArchGuard 0.3 · OCaml 实验版

[下一阶段架构提案](docs/ADR-001.md) · [三个可复现实验](docs/experiments/README.md) · [里程碑](MILESTONES.md)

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

用途是给 DSH / Hermes 提供共享的本地命令。尚未安装宿主插件。Linux x86_64 可先试包内程序，需要兼容的 glibc 和 libzstd。其他环境从源码构建。已测 Debian 13、OCaml 5.3、Yojson 2.2.2。

```sh
./archguard check --contract contract.json --facts facts.json --json
./archguard context --contract contract.json --facts facts.json --memory memory.json --json
```

从源码重建可在 Debian 安装 ocaml、libyojson-ocaml-dev、make、gcc、python3 后执行 make clean && make test。Python 只用于测试。命令参数顺序固定。宿主读取 stdout 的 JSON，退出码 0 表示所给图通过，1 违反，2 证据不足，3 输入或执行错误。非零状态不能沿用上次上下文。

## 复现绕行

在 facts.json 的 calls 末尾增加 ["Review.run","Helper.save"] 和 ["Helper.save","Disk.write"]。保留原来的合法调用。重新执行两条命令，应返回 R1 和三节点路径，且没有 context。恢复样例后把 revision 改成 r3，记忆全部失效。

## 输入边界

这是设计稿 M0 的单能力子集。contract.json 只接受一个能力的 id、provider、entries、sinks，四者中符号角色互斥。facts.json 表达单一生产配置的声明和确定调用。gaps 为未解决问题字符串数组，任何缺口保守阻断通过。入口需可达关卡，关卡需可达至少一个写入端，删去关卡后不得到达任何写入端。每个入口返回一条最短旁路。没有检查执行顺序、快照行为或真实源码完整性。

kernel.mli 隐藏 GADT 构造器。仅 verify 成功生成的 verified snapshot 可输入 context。该保证仅限正常类型安全的 OCaml 调用，不能防止调用者提供不实 JSON。

memory.json 为外部保存的记录。仅纳入同能力、同 revision、confirmed 且所有 requires 递归有效的记录，依赖优先。缺项、循环、旧版本以及依赖旧记录的结论均被排除。旧 context 命令未限制字数，未做语义判断。revision 和 confirmed 由输入方声明，无自动证明。正式接入须由可信前端绑定实际源码、规则与证据版本，并保护确认权限。当前输出仅供离线实验，不能授权自动合并。

## 包结构

kernel.ml 与 kernel.mli 为治理内核及其公开接口，main.ml 为 CLI。test.py 包含负向编译、图及记忆回归。validation.txt 为实测输出。licenses 收录随程序使用的 OCaml 和 Yojson 软件包版权说明。

[里程碑](MILESTONES.md) · [架构设计](docs/DSH-Hermes-ArchGuard-v0.1.md)
