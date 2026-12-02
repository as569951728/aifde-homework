# W05 Ant Design Pro 验收演示台

React、Ant Design、ProComponents 前端及 Python 本地 API 服务。包括案例背景、预期与实际结果、个人试用记录、待核问题查看、材料线索草稿及独立合成闭环练习。

安装、输入恢复及本机启动见上级 [W05 README](../README.md)。需要先恢复同版输入并重建后端准备目录，再执行 `npm ci`、`npm run build` 和 `./start.command`。

页面默认 `http://127.0.0.1:8781/`。网络故障明确记录为失败，不能作为通过依据；业务依据未决与技术运行失败分别显示。模型使用 DeepSeek，凭据只从本机环境或终端隐式输入取得。

```sh
../实操工程-v3/.venv/bin/python -m unittest -v test_console.py test_lifecycle.py test_launcher.py
```

运行数据库、草稿、历史验收明细和服务日志不在仓库中。核验资料以本机输入提供；新实例的运行和人工记录从空开始。材料草稿不自动采用，不自动触达会员、发券或关闭原待核个案。
