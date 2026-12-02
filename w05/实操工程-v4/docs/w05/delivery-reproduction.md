# W05 V4.1：提交包复跑顺序

> 本页对应 **完整 V4.1 作业 ZIP** 的执行步骤。GitHub 本次只发布源码、测试与说明，未包含完整包的 file-manifest.json、报告证据、历史夹具或原始输入。请先取得已验证的完整 V4.1 包并解压，再在该解压根目录执行以下命令；不能在仅有代码的克隆目录直接运行本页全流程。
> 完整包 SHA256：`7fee8b347d3fde5731797623d9a055f440407437fe279ae1743f9461ce1582f7`。这不是完整包的下载链接，也不表示已在课程平台交作业。

V4.1 修复交付依赖、引用和复跑说明，业务实现继续使用 V4。原工程 504 项通过与 ZIP 独立复现是两份不同证据。包内历史模型记录没有在本次重新调用 DeepSeek；原失败日志保留。

## 1. 新目录和环境

将 ZIP 解压到空目录，并进入解压根目录。不要复用旧工程的 prepared 或 home。Python 使用 3.11；创建 `.venv` 后安装 `requirements-w05.lock.txt`。本次验证复用本机已锁定的 Python 依赖，未证明全新操作系统安装通过。

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-w05.lock.txt
.venv/bin/python tools/w05_delivery.py restore-raw --source /同版原始输入目录
.venv/bin/python tools/w05_delivery.py preflight
```

restore-raw 对 requests/raw-input-provenance.json 中全部 21 份文件核 SHA256（原 19 份数据/知识文件，加 manifest 与 README），只复制哈希匹配的原文件到 data/w05-v2。preflight 校验包文件清单、全部已观测测试输入、原测试源码、历史夹具完整输出及独立业务预期输入。任何缺失或漂移均报错，不跳过测试。

## 2. 准备 → 绑定 → 初始化 → 新导出

以下路径名沿用 V4 运行契约，但它们属于本次新解压目录，和旧工程没有共享业务状态。

```sh
.venv/bin/python tools/w05.py prepare --input requests/prepare.json --output work/prepared-v4
.venv/bin/python tools/w05.py bind --input requests/bind.json --output work/bind-result.json
.venv/bin/python tools/product.py init --home work/home-v4
.venv/bin/python tools/w05_delivery.py export --output work/export-v4.1-new
```

最后一条依次执行：原生 export（读取本目录 requests/export.json 指向的新 prepared、新 binding）→补齐报告依赖和运行文件→核新导出文件没有被旧快照覆盖→运行公开自检→生成导出清单。真实命令和退出码保留在本次执行记录。也可以用下列命令单独重跑公开自检，输出必须为新文件：

```sh
.venv/bin/python tools/w05_check.py --submission work/export-v4.1-new --prepared work/prepared-v4 --binding work/home-v4/member-binding.json --output work/public-check-new.json
```

**禁止把包内旧 artifacts/w05 导出快照与本次新 binding 配对检查。** 包内导出是生成该包时的冻结快照；重绑后只使用上面重新导出的目录。delivery/export-lineage.json 与 export-binding-snapshot.json 记录打包时的匹配关系，绝不是要求把历史绝对路径复制回来。任何客户代码、规则、数据、指标库或业务模型文件变更后都应使用新 prepared/home 重新走全流程；不要覆盖已冻结目录。

## 3. 完整测试与结果核对

```sh
.venv/bin/python tools/w05_tests.py --output work/test-runs/package-reproduction
.venv/bin/python -m unittest discover -s acceptance-console -p 'test_*.py'
.venv/bin/python -m unittest discover -s delivery -p 'test_*.py'
.venv/bin/python tools/w05_delivery_verify.py --output work/delivery-verification
```

后端完整集应发现并执行 504 项，失败、报错、跳过、未完成均为 0。验收台 30 项与新增交付工具回归另列。verify 检查新准备/绑定依赖都在解压根目录，哈希与当前版本一致；对照冻结的业务状态、A～C/E 直接查询、两项金额/人数指标，并执行引用检查。比较结果来自事先冻结的证据，不把新计算输出当成预期。不是重新跑所有模型问题、所有指标、D 隔离实验或正式业务验收。

每次结果保存到新目录；若失败，保留该目录并另建重试目录。包里已有 build/precheck/历史测试通过不代表你本次执行通过。

## 4. 历史证据及尚未完成

delivery/history 保留 V4 自查与失败测试、修路径前索引。setup 与 evidence 中原实验的运行时间、绝对路径、合成调用请求、旧绑定哈希属于历史溯源，不能照搬运行；当前导航和历史引用对照见 delivery/reference-audit.json。原阶段脚本 run_s1_projection.py、run_s2_public_records.py 不属于 504 项自动发现测试，也不属于本次复跑入口；其已退役路径和未重跑范围在依赖清单单列。

历史人工实施工时仍为缺失，不能用工具墙钟补算；用户三条独立学习练习未由 AI 标记完成。真实业务新增补证、采用、关闭仍为 0；正式验收未签署。按原问题号交小林/老周核验，收到材料后仍须核依据、显式采用、新批次重算、对账与有权人员复核；收到不等于解决。缺失账户补入、迁移更正、其他备注采用、跨类型关闭等既有未实现范围保持披露。本次仅本地修复，不上传课程材料、不代交作业。
