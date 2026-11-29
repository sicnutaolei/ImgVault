# ImgVault 打包与分发

## 产物

`build.bat` 使用 Nuitka 的 standalone 模式编译：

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

## 运行与日志

- 主程序为无控制台窗口模式，错误写入 `%LOCALAPPDATA%\ImgVault\logs\imgvault.log`。
- 设置文件由 `QSettings(ImgVault, ImgVault)` 写入用户注册表（与源码运行一致）。

## 已验证

- 打包后 offscreen 启动成功，主窗口创建并写入启动日志。
- 用同一 Nuitka 工具链编译的验证程序在 **windowed + 多进程** 模式下跑通完整管线：
  3 张成功、1 张 alias、1 张失败、1 个相似组、1 个 delta 资产（节省 43,259 字节），
  全部资产验证通过，delta 导出像素正确。