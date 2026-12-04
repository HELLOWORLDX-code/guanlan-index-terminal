# 构建、测试与安全边界

这是开发源码快照，不提供安装包。不提供任何私有金融数据、许可证据或凭据。不要把本机老运维脚本当新用户安装流程。

## Python离线研究测试

Python 3.11+。先从仓库根运行公开内容检查：

```powershell
python -I -B tools/check_public_source.py
python -I -B guanlan/tools/offline_test_guard.py --project-root guanlan --pattern test_daily_valuation.py --temp-parent .
```

该估值引擎专项使用合成夹具。护栏先于项目导入，拒绝网络、凭据和未授权真实库写；检查最终`guardErrors`及退出码，不能只看unittest绿色。它不是恶意代码沙箱。测试会在仓库根生成被.gitignore排除的`guanlan-offline-*`目录，不把夹具当真实行情。

本轮另外运行`test_history_chart.py`：43项中有2项尝试启动本地HTTP服务器，被零网络护栏阻断，最终BLOCK（0 failure、2 error、guard_denied_io_recorded）。没有放行网络、删测试或把41项无错误伪装成43项全通过。需要为本地HTTP契约单独设计隔离验收；此处默认推荐的是另一套22项纯引擎测试，不是原套件的替代通过证明。

不要直接运行全套采集、回补、准入、凭据或调度脚本；有些历史测试仍引用原固定路径，须先改为隔离夹具。不得降低校验来让测试通过。

`legacy/early-mvp/`是有明确风险的早期代码，既不属于安全默认测试集，也不是启动指南。尤其不要导入其目录扩展脚本：顶层代码可能直接写库。没有执行这些旧文件来验收本次补充上传。

## C#纯逻辑测试

需要.NET 10 SDK，示例只运行日期刻度纯逻辑：

```powershell
dotnet run --project desktop/GuanlanDesktop/tests/DateTicks.SelfTest/DateTicks.SelfTest.csproj
```

这不启动WinUI，不证明整个应用可构建或视觉体验通过。其他SelfTest依赖不同，不应直接把全部runner当安全默认入口。

## WinUI应用（尚不可承诺清洁构建）

原目标`net10.0-windows10.0.26100.0`，需要Windows、匹配.NET/Windows SDK与Windows App SDK依赖。原工程显式打包本机Configuration和Assets，本仓库刻意不提供私有数据和未核实素材，所以原工程可能报告缺文件。仍存在固定E盘路径、包身份和运行时/注册差异。

应先实现公开的“无数据受限空态”资源/配置准备和路径参数化，再验证清洁构建、注册、首次启动、二次启动与关闭。不要复制原私人快照，不要造假签名或跳过许可，不要为了打包复制本机.NET二进制。`candidates/`不能直接作为已验收安装器使用。

## Web研究壳

检查`web/package.json`所固定的Next/React版本和锁文件。需要兼容Node.js和npm，并从其包源下载依赖：

```powershell
cd web
npm ci
npm run typecheck
npm run lint
npm test
npm run build
```

本次没有安装或下载Web依赖，没有运行完整Web生产构建；仅直接用Node执行了源码合同脚本。`npm test`是源码合同检查，不是浏览器E2E，也不能证明真实后端接通。

## 数据接入

没有一条在新环境自动补齐全部金融数据的安全命令。取得自己的有效数据许可后，还需身份、PR/TR变体、字段单位、日期/PIT、历史连续性与独立验收。不要复用本机许可/信任锚，也不要将已有代码能力当作接口账户权限。
