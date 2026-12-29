# 云屿自媒体工作台

从选题、口播文案到剪辑和发布复盘，工作台把一个内容团队的日常工作放在同一处。这个社区版包含 1.4.76 工作台、独立的 2.1.0 剪辑台原型、资产中心示例和爱给素材工具。各模块可以分别使用。

**第一次体验可以先打开资产中心。** 下载并解压仓库，在浏览器中打开 [asset-center/studio.html](asset-center/studio.html)。试着给茶铺里的瓷猫换一张图、试听两版提示铃，再回到原来的镜头查看引用。离线示例不需要模型密钥，数据保存在当前浏览器中。清除网站数据前请先导出备份。

|想完成的事|从这里开始|
|---|---|
|管理选题、脚本、账号和发布记录|[工作台前端](frontend) · [Python 服务](src/yunyu_shortvideo_factory)|
|配置桌面端连接自己的工作台|[Electron 客户端](desktop-app)|
|在本机管理素材、配音和渲染|[剪辑台](cut-studio)|
|比较角色、音效与画面版本|[资产中心源码](asset-center) · [演示素材说明](asset-center/ART.md)|
|接入爱给开放平台|[素材工具](aigei-mcp)|
|编排开场和分镜|[云屿画布](https://github.com/lychee20000105/yunyu-canvas)|

## 在本机启动工作台

准备 Python 3.12、uv 和 Node.js 22。先在仓库根目录执行以下命令，然后访问 <http://127.0.0.1:8877/>。

```sh
uv sync --python 3.12 --frozen --no-dev
npm ci --ignore-scripts
npm run build:web
uv run --frozen --no-dev uvicorn yunyu_shortvideo_factory.app:app --host 127.0.0.1 --port 8877
```

网页资源会生成到 `web/`。开发界面时，可保留服务进程，另开终端运行 `npm run dev:web`。桌面端连接检查使用 `npm run check:desktop:server-config`。仓库中的示例服务地址均需换成自己的地址。

本地运行默认使用独立的数据目录。可通过 `YUNYU_DATA_ROOT`、`YUNYU_LIBRARY_ROOT` 和 `YUNYU_MODEL_CACHE_ROOT` 指定数据、素材库和模型缓存。可选服务的环境变量见 [.env.example](.env.example)。运行前由自己的终端或服务管理器设置需要的值。请将本地模式限定在回环地址，切勿直接暴露到公网。

## 单独运行剪辑台

先停止占用 8877 端口的工作台服务，再在仓库根目录执行以下命令。这里提供实验性的网页客户端和本地服务。首次安装可能需要下载较大的 Python 依赖。

```sh
cd cut-studio
uv sync --python 3.12 --frozen --no-dev
cd client
npm ci --ignore-scripts
npm run build
cd ..
uv run --frozen --no-dev uvicorn studio.app:app --host 127.0.0.1 --port 8877
```

打开 <http://127.0.0.1:8877/>。前端产物在 `cut-studio/web_dist`，可以通过 `STUDIO_DATA_DIR` 指定该服务的数据目录。部分本地 AI 功能依赖 Apple 芯片、额外模型和媒体工具，按需配置。

## 重建资产中心与测试素材工具

在仓库根目录分别执行以下命令。第一条会重建独立 HTML，第二条只运行离线测试。

```sh
(cd asset-center && npm ci --ignore-scripts && npm run build)
python3 -B aigei-mcp/test_server.py
```

使用爱给服务时，设置 `AIGEI_API_KEY` 或参考 [配置示例](aigei-mcp/.env.example) 在同一目录创建本地 `.env`。获取素材前请确认版权范围和费用。部分服务会消耗额度。

## 许可与数据

原创代码按 [MIT 许可](LICENSE) 开放。参考项目和组件见[第三方说明](THIRD_PARTY_NOTICES.md)与[资产中心依赖许可](asset-center/THIRD-PARTY-NOTICES.txt)。[模板预览](assets/template_previews/LICENSE.md)用于演示节奏和构图。模型权重、第三方媒体和服务各自遵循其许可。部署配置、真实密钥、客户素材、个人音色与本地模型不随代码提供。
