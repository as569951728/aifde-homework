# W05 全量代码：会员身份关联与运营助手

当前实现为 V4，包含后端平台、客户适配规则、LinkML、测试、模板、工具、指标配置与 Ant Design Pro 演示台。接续原仓库 `w01`–`w04` 的分周结构。

## V4.1 交付工具源码（2026-12-02）

业务运行实现继续使用 V4；本次同步完整 V4.1 本地修复包中的新增源码：

- [依赖校验、原始输入恢复与重新导出](实操工程-v4/tools/w05_delivery.py)
- [新目录业务与绑定验证](实操工程-v4/tools/w05_delivery_verify.py)
- [证据路径递归检查](实操工程-v4/tools/w05_reference_audit.py)
- [7 项交付工具回归测试](实操工程-v4/delivery/test_delivery.py)
- [完整包的复跑顺序及前提](实操工程-v4/docs/w05/delivery-reproduction.md)

上述四份源码与已验证 ZIP 字节一致；同时补入 V4 历史阶段的五个生成/验证脚本，供源码追溯，不把它们作为 V4.1 当前复跑入口。旧业务源码和原 504 项测试保持。

**本仓库是代码发布，不是完整 V4.1 交付包。** 完整包包含运行所需的报告证据、历史测试材料和冻结导出；它们继续本地保存。仅克隆代码不能完成 V4.1 全量复现。需要完整包后，按上方说明恢复同版原始输入，再 prepare → bind → init → 重新 export → 自检，不用旧导出快照搭配新绑定。

交付工具的独立单测只使用临时合成输入，可在代码目录运行：

```sh
cd 实操工程-v4
python3.11 -m unittest discover -s delivery -p 'test_*.py' -v
```

完整 V4.1 ZIP 曾在新目录通过 504 项后端、30 项验收台、7 项交付工具测试及 20 项公开自检；这是本地完整包证据，不代表此无数据代码克隆已执行相同流程。历史人工工时缺失、本人三条独立学习练习、真实业务补证与正式验收均保持未完成。代码提交也不代表课程表单提交或老师评分。

## 代码入口

- [客户身份、属性、限制与补证采用](实操工程-v4/customer/w05/)
- [共享平台与业务工具](实操工程-v4/platform/)
- [运行、测试和导出 CLI](实操工程-v4/tools/)
- [全部后端测试与夹具](实操工程-v4/tests/)
- [指标库配置](实操工程-v4/work/library/)
- [React / Ant Design Pro 前端与本地服务](acceptance-console/)
- [代码文件哈希清单](SOURCE-MANIFEST.json)

本次公开范围为代码、测试、模板、规则配置、依赖锁文件与运行说明。业务数据、逐条核验材料、验收记录、交接清单、课程 ZIP、活动数据库、凭据和本机环境保留在本地。

## 恢复本机输入

代码保留现有文件接口；需要数据的测试、准备流程及演示页面，先恢复同版输入。`LOCAL-INPUTS.json` 只记录相对路径、文件大小与哈希，不含数据正文。

从仓库根目录执行，将示例路径替换成原本机 W05 工作目录：

```sh
cd w05
python3.11 restore_inputs.py --source /path/to/original/AIFDE/W05
```

恢复工具只从本机复制，先核对整批哈希，缺文件或版本不符会停止；已有不同内容不会被覆盖。若没有原本机输入，应先取得同版课程材料并按原流程生成对应输入。不要以空文件替代缺失依据。

## 安装、重建、运行

需要 Python 3.11 和 Node.js / npm。在 `w05` 目录执行：

```sh
cd 实操工程-v4
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-w05.lock.txt
.venv/bin/python tools/w05.py prepare --input requests/prepare.json --output work/prepared-v4
.venv/bin/python tools/w05.py bind --input requests/bind.json --output work/bind-v4.json
.venv/bin/python tools/product.py init --home work/home-v4
.venv/bin/python tools/w05_tests.py --output work/test-results-fresh
cd ../acceptance-console
npm ci
npm run build
../实操工程-v4/.venv/bin/python -m unittest discover -p 'test_*.py' -v
./start.command
```

准备、绑定及测试输出使用新目录，不覆盖旧批次。模型使用 DeepSeek，通过本机环境 `DEEPSEEK_API_KEY` 或 `FDE_MODEL_KEY` 配置；启动终端未配置时会提示隐式输入，密钥不写入文件。

页面：`http://127.0.0.1:8782/`。空闲时用 `./start.command --restart` 重启。`start-local.command` 专供原作者 Mac 的 `127.0.0.1:7897` 代理；其他机器用自己的网络配置和 `start.command`。Codex 临时执行代理不能作为长期后台网络。

新克隆从空运行记录开始；`verify_http.py` 面向已完成案例和合成练习的实例，不是空数据库启动测试。原本机验收记录不随代码导入。

## 验证与边界

发布前在独立复制目录、同版本本机输入与锁定依赖下，后端 504 项测试通过、演示台 30 项测试通过，TypeScript / Vite 构建通过。代码逐文件保持对应哈希；不将此验证表述为无数据条件下的运行或全新操作系统安装。

现有采用能力覆盖范围内的 CRM 退款更正、已有账户端点身份核查更正、原条目联系渠道确认。迁移更正、缺账户补入、其他备注采用和跨运行统一看板继续列为后续能力。技术测试、个人验收、课程批改和正式业务签署分别记录。

## 本次 V4 修订

验收记录要求原题且 validation_passed 为真正布尔 true、validation_code 为 GROUNDED；被拦截的降级答案不可通过，正确待核和拒绝可按预期验收。姓名字段增加 NA/N/A 缺失标记边界；新增身份待核分组生成工具。旧V3源码保留，V4从新目录准备并绑定，演示台切换8782。

原工程已完成119项原生核对、2题各3次DeepSeek实测与20项公开检查；这些是指定范围证据，不代表任意自然语言覆盖或业务签署。完整执行记录和业务交接留在本机。
