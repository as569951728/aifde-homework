# W06 数据安全边界

交付复核版 v1.3，冻结候选 `7107c1fcff38937066c42a624ddd6013d4d063c9019734149f643129dc1a3296`。这份课程实验基于 W05 v6.1，覆盖会员召回、会员详情和指标查询中的角色、门店及字段范围。

- [交付 ZIP](https://github.com/as569951728/aifde-homework/releases/download/w06-submission-v1.3-20261214/W06-review-v1.3-7107c1fc.zip) · [GitHub Release](https://github.com/as569951728/aifde-homework/releases/tag/w06-submission-v1.3-20261214)
- [项目启动说明](docs/w06/01-项目启动说明.md) · [作业说明](docs/w06/02-作业说明.md) · [数据安全方案](docs/w06/data_security_plan.md)
- [客户层](customer/w06/) · [平台 W06 模块](platform/fde_product/w06/) · [工具入口](tools/) · [测试](tests/) · [安全测试报告](artifacts/w06/security_test_report.json)

源码目录包含 W06 应用、命令入口、测试与所需共享代码。复现时先按启动说明从课程工程、W05 v6.1 和离线依赖附件装配。附件文件名与校验值见 [附件清单](artifacts/w06/attachments.json)。准备数据、虚拟环境和运行记录在本地按需生成。Release 下载名为 `W06-review-v1.3-7107c1fc.zip`，可直接使用本页的启动说明。包内说明使用本地原文件名。

父版基础任务为 7/10。当前版录制请求有 11 次原始扫描命中，复核为生日缺失标记匹配。当前版完整原生矩阵和真实误拒率待验证。离线启动与 T6 演示证据见安全测试报告。
