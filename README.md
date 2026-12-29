# ArchGuard 0.1 · OCaml 实验版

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

memory.json 为外部保存的记录。仅纳入同能力、同 revision、confirmed 且所有 requires 递归有效的记录，依赖优先。缺项、循环、旧版本以及依赖旧记录的结论均被排除。未限制字数，未做语义判断。revision 和 confirmed 由输入方声明，无自动证明。正式接入须由可信前端绑定实际源码、规则与证据版本，并保护确认权限。当前输出仅供离线实验，不能授权自动合并。

## 包结构

kernel.ml 与 kernel.mli 为治理内核及其公开接口，main.ml 为 CLI。test.py 包含负向编译、图及记忆回归。validation.txt 为实测输出。licenses 收录随程序使用的 OCaml 和 Yojson 软件包版权说明。
