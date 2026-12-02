# V4 验收台

先按 [W05运行说明](../README.md) 恢复本机同版输入、准备和绑定V4。使用 npm ci、npm run build 构建，再运行 ./start.command。端口8782；密钥仅通过进程环境/交互输入。当前实例记录不随代码迁移。

新验收门槛要求 GROUNDED 与严格布尔校验通过。测试：python -m unittest discover -p 'test_*.py' -v。
