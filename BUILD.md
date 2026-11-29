# 图匣 ImgVault 打包与分发

## 产物

`build.bat` 使用 Nuitka 的 standalone 模式编译，当前目标版本为 1.2.0（文件版本 1.2.0.0）。

```
dist\ImgVault.dist\
  ImgVault.exe        <- 主程序
  PySide6\            <- Qt 运行时与平台插件
  python313.dll       <- 内嵌 Python 运行时
  PIL\ numpy\ ...     <- 第三方依赖
```

**分发时必须整个 `ImgVault.dist` 文件夹一起拷贝**，只拷 `ImgVault.exe` 无法运行。
目标机器无需安装 Python 或任何依赖，支持 Windows 10/11 x64。

## 构建

Nuitka 不能使用 Microsoft Store 版 Python（其 `libs` 目录受系统保护，无法链接
`python313.lib`），因此需要一个 python.org 安装的 3.13 作为独立构建环境：

```bat
winget install --id Python.Python.3.13 --scope user

py -3.13 -m venv .venv-build
.venv-build\Scripts\python.exe -m pip install -r requirements.txt "nuitka>=2.7" ordered-set ziglang
```

之后每次构建只需运行：

```bat
build.bat
```

`build.bat` 会把 `ziglang` 加入 `PATH` 并自动下载/缓存 Zig 编译器；仓库里没有
MSVC 时也可构建。首次构建约 1 分钟，之后走 Nuitka 缓存会更快。

## GitHub Actions 发版

工作流：`.github/workflows/release.yml`

- **只有推送 `v*` 标签才会触发**，普通分支提交不会构建；
- 依次运行测试、校验标签与版本号一致、Nuitka standalone 构建、zip + SHA-256 打包、
  创建 Release 并上传产物；
- 也支持在 Actions 页面手动 `workflow_dispatch` 补发（标签取自版本号）；
- 版本号唯一来源：`imgvault/__init__.py` 的 `APP_VERSION`，必须与标签一致。

发版步骤：

```bat
rem 1. 修改 imgvault\__init__.py 中的 APP_VERSION，例如 1.2.0
rem 2. 提交改动
git add imgvault\__init__.py
git commit -m "chore(release): 1.2.0"
git push

rem 3. 推送标签，触发 CI 构建与发布
git tag v1.2.0
git push origin v1.2.0
```

标签与 `APP_VERSION` 不一致时 CI 会在测试后直接失败，不会发布。

发布产物：`ImgVault-<version>-win64.zip` 与 `.sha256`，目标机器解压后运行
`ImgVault.exe`（整个目录一起分发）。

已发布版本：

- `v1.1.0`：Release Build 成功；zip 55,280,409 字节；EXE 1.1.0.0；
  SHA-256 `5db0c19453df0ad840e0a8eaace15ed05271628cff7ccc101a0a44e041285f28`。
- 当前源码 1.2.0 尚未发布；`build.bat` 已同步到 1.2.0.0。

## 运行与日志

- 主程序为无控制台窗口模式，错误写入 `%LOCALAPPDATA%\ImgVault\logs\imgvault.log`。
- 设置文件由 `QSettings(ImgVault, ImgVault)` 写入用户注册表（与源码运行一致）。

## 已验证

- 打包后 offscreen 启动成功，主窗口创建并写入启动日志。
- 用同一 Nuitka 工具链编译的验证程序在 **windowed + 多进程** 模式下跑通完整管线：
  3 张成功、1 张 alias、1 张失败、1 个相似组、1 个 delta 资产（节省 43,259 字节），
  全部资产验证通过，delta 导出像素正确。
- 上述验证对应 1.0.0.0 附近的构建；1.1.0 已通过 GitHub Actions 构建并发布，
  EXE 版本资源为 1.1.0.0；1.2.0 的库重定位改动尚未重新编译验证。