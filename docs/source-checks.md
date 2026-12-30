# 用 ArchGuard 0.4 复查候选源码

适用于一个已界定的 Python 生产目录、一个能力和一个写入资源。工具读取源码和路由清单，不导入被检模块，不执行项目脚本，不读取 Agent 的提案、记忆或历史判定。请使用可信的 ArchGuard 程序、配套的 `frontend/`、Python 解释器和原策略。命令不会替你验证这些文件来自受保护分支。

## 在临时目录复现一次合并旁路

在仓库根目录先执行 `make`。下面的例子只写临时副本。原有的 `store.commit` 会调用空的 `helper.save`，然后写入技能文件。

```sh
(
set -eu
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
policy=examples/skill/policy.json
base=examples/skill/src
cp -R "$base" "$tmp/head"

# 修改甲让入口额外调用辅助函数。此时辅助函数不写文件。
cat >"$tmp/head/review.py" <<'PY'
import helper
from store import commit

def run():
    commit()
    helper.save()
PY
./archguard scan --policy "$policy" --root "$tmp/head" --json

# 修改乙让辅助函数写入。同一函数现在也能从入口绕过提交服务到达。
cat >"$tmp/head/helper.py" <<'PY'
from pathlib import Path

def save():
    Path("skill.txt").write_text("extra")
PY
status=0
./archguard compare --policy "$policy" --base "$base" --head "$tmp/head" --json || status=$?
test "$status" -eq 1

# 去掉修改甲后，只剩提交服务调用辅助函数。重新检查修改乙。
cp "$base/review.py" "$tmp/head/"
./archguard scan --policy "$policy" --root "$tmp/head" --json
)
```

预期依次为 `pass`、`block`、`pass`。中间一次的 `head.issues` 应有如下最短旁路。保留下来的原路径仍满足 R2。

```text
review.run  →  helper.save  →  pathlib.Path.write_text
 review.py:6    helper.py:4
```

每一跳对应 `sites` 中的文件和行号。相同调用重复出现时，`coverage.sites` 保留所有已解析位置，路径见证取第一处。样例只证明声明的结构。两次写入的内容、必要性和先后次序都需要另行验证。

## 接入一个受管目录

1. 在目录外保存[受保护策略](../examples/skill/policy.json)。`schema` 为 1，`profile` 固定为 `production`。`resource` 指定一个规范的相对 POSIX 目标路径，如 `skill.txt`。`files` 列出全部 Python 模块。契约给出能力 ID、入口列表、唯一提交服务与允许的终端列表。不同角色的符号不得重叠。
2. 目录内放置平铺的 `.py` 模块和 [routes.json](../examples/skill/src/routes.json)。路由清单应来自实际生产注册信息。示例使用手写清单，工具无法发现外部宿主中从未导出的入口。入口与服务按定义位置写成 `模块名.函数名`。
3. 运行 `./archguard scan --policy POLICY --root DIR --json`。任何新增或消失的文件、入口和无法分类的写入都要核对。额外目录、生成文件、软链或特殊文件会产生缺口，根目录正常的 `.git` 文件或目录除外。将缓存、日志和报告留在受检目录外。

只支持无参顶层函数、文档字符串、`pass`、无参直接调用、平铺模块间的绝对导入、别名和可解析的转导出。写入路径和数据参数都必须是相应类型的位置字面量。

| 识别到的调用 | `contract.sinks` 中的名称 | 与 `resource` 对照的值 |
|---|---|---|
| `Path("skill.txt").write_text("ok")` | `pathlib.Path.write_text` | Path 参数 |
| `Path("skill.txt").write_bytes(b"ok")` | `pathlib.Path.write_bytes` | Path 参数 |
| `os.replace("tmp", "skill.txt")` | `os.replace` | 第二个参数 |
| `os.rename("tmp", "skill.txt")` | `os.rename` | 第二个参数 |

移动的源和目标须不同。路径拒绝绝对路径、空段、点段、反斜线、控制字符和仅含空白的段。按字面值核对目标，不解析运行时工作目录、挂载或符号链接。写入另一个资源会产生缺口，不能用日志写入证明技能保存仍然可达。报告只显示调用符号与位置，不回显写入内容或目标路径字面量。

包目录、相对或循环导入、动态调用、参数传递、装饰器、条件语句、其他外部调用等超出当前范围。相关位置按未知处理。不要把本样例的策略直接用于混合语言仓库。单个文件上限为 2 MiB，每次采集的模块内容合计上限为 16 MiB。被检文件超限产生缺口，策略超限为配置错误。

## 读懂报告

- `subject` 给出能力、配置、Python 版本，以及源码树、规范化策略、检查器和前端的 SHA-256 摘要。树摘要覆盖受支持文件的名称、类型和原始内容，包括路由清单。对未读取的异常条目只记录可取得的名称与类型。这是被检目录的身份，不能直接当作 Git 提交号或签名。
- `coverage` 列实际模块、注册入口、观察到的终端种类与纳入图的调用位置。用受管入口正向搜索，再从写入端反向搜索。若某个未归属函数复用了一段合规写入路径，也会报告缺口。
- `rules.R1` 检查删除服务节点后各入口是否仍能到达受管写入端。`rules.R2` 检查各入口能否到达服务，以及服务能否到达至少一个受管写入端。已知旁路优先拦截，同时保留未决缺口。缺少必要路径只有在提取与清单证据完整时才构成 R2 违规。`rules.R3` 始终为 `not_run`。
- `issues` 中的 `R1` 给出路径和每一跳位置，`R2` 给出缺少必要路径的起点，`unknown` 给出缺口原因。文件解析失败属于证据缺口。策略损坏、源目录不存在、解释器或前端故障属于输入或执行错误。

## 对照规则与代码变更

命令接收两个已准备好的目录，不负责构造 Git 合并结果。使用实际待合并的目录作为 `HEAD_DIR`。只有本次也提交了策略变更时，才需要最后的 `--proposed-policy` 参数。

```text
./archguard compare --policy PROTECTED.json --base BASE_DIR --head HEAD_DIR --proposed-policy PROPOSED.json --json
```

| 字段 | 使用的规则与源码 | 对总判定的影响 |
|---|---|---|
| `base` | 受保护策略和基线目录 | 展示修改前的问题，允许候选修复已违规的基线 |
| `head` | 受保护策略和候选目录 | 确认违规时总判定为 `block`，候选规则不能覆盖它 |
| `proposed` | 提议策略和同一份候选快照 | 供独立审查。策略内容有变化时，总判定至少为 `unknown` |

仅键顺序、格式、清单顺序变化不构成策略变更。其余变化返回 `policy_changed: true` 与 `review: policy_change`。调用方读取顶层退出码和判定，不能只取 `proposed.decision`。错误为 3，违规为 1，未知或待审为 2，所请求的结构检查通过为 0。

## 多个 Agent 一起工作

同一套固定的工具可以从不同工作目录运行，命令行路径按调用者的目录解释。Python 前端通过隔离模式启动，禁用字节码写回。检查过程不创建共享报告、后台服务或 Git 钩子。并发保存报告时，请用不同的输出文件。

每次采集会比对两次文件清单与读取结果，发现变化时不放行。这不能提供原子快照。需要可复验的判定时，固定输入目录、检查工具和策略，在完成合并后重新运行。不要同时修改同一个源文件、替换前端或运行 `make clean`。构建本身使用独立临时目录，编译成功后才替换可执行文件。

## 复核

`make test` 含旧版回归与[源码工作流测试](../tests/test_source_cli.py)。`make test-exhaustive` 会另起四个工作线程，在相互独立的临时目录内生成三函数、一写入端的全部 4,096 张调用图，包含自环和互递归。每张图通过真实 `scan` 解析，以[枚举简单路径](../tests/exhaustive_source.py)对照提取结果、最短旁路、失联起点、未归属路径和退出码。该集合不代表生产项目的违规率。
