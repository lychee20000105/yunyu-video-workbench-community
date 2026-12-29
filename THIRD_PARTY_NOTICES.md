# Third-party notices

云屿内容运营 Agent v1.x 的实现参考了以下公开项目。所有业务代码均在本项目内重新实现，不执行未知安装脚本，也不复制第三方品牌和界面。

## Cheat on Content

- 项目：https://github.com/XBuilderLAB/cheat-on-content
- 固定版本：`77b903f9aa17c1a9a60ab57ef64ab9eba8a41cba`
- 许可证：MIT
- 用途：内容初始化、对标学习、选题、评分、隔离盲预测、发布登记、T+3 复盘、Rubric 演进和迁移约束。
- 改造：按云屿摄影、本地生活口播、小红书摄影和本地商家运营的数据契约重新实现；保留来源、许可证和固定提交记录。

## HanaAgent / openhanako

- 项目：https://github.com/lilimozi/openhanako
- 固定版本：`1aa50490873b7862ee77692d7af55f6d8ff62432`
- 许可证：Apache-2.0
- 用途：只参考会话管理、记忆隔离、服务端优先、技能隔离和渐进披露思路。
- 改造：未复制其代码、人格、品牌或界面。

## OpenClaw

- 项目：https://github.com/openclaw/openclaw
- 固定版本：`ba826be268a75a63014021e040e8c960866b9d4f`
- 许可证：MIT
- 用途：只参考本地控制平面、会话隔离、工具权限和安全默认值。
- 改造：未复制其多渠道、多 Agent、电脑控制、代码、品牌或界面。

## Browser privacy research references

- 项目：https://github.com/apify/fingerprint-suite
- 许可证：Apache-2.0
- 用途：审查浏览器环境档案、信号一致性和可审计配置的公开实现思路。
- 本项目处理方式：不引入其 fingerprint injection，不修改 Canvas、WebGL、字体、时区、语言或 Navigator API；只采用账号资料夹、网络出口和环境审计的边界思路。

- 项目：https://github.com/rebrowser/rebrowser-patches
- 许可证：以仓库当前许可证文件为准，接入前需重新核对固定提交。
- 用途：审查自动化运行时泄漏的公开讨论。
- 本项目处理方式：不引入隐藏自动化或绕过平台检测补丁；当前账号浏览器是用户可见的 Electron 浏览器窗口，不运行 Playwright/Puppeteer 自动发布链路。
