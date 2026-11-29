# 图匣 ImgVault

> 图片压缩、相似分组与像素残差差异存储的 Windows 桌面工具

[![Release Build](https://github.com/sicnutaolei/ImgVault/actions/workflows/release.yml/badge.svg)](https://github.com/sicnutaolei/ImgVault/actions/workflows/release.yml)

图匣（ImgVault）把常见图片压缩为 WebP（默认 q95），用 pHash / dHash 标记相似图片，对同尺寸近重复图片保存“完整底图 + 像素残差”的差异数据；最终清理只把成功源文件送入系统回收站，失败原件移入 `failed/`，跳过项完全不动。

## 功能

- 目录选择 / 拖拽，支持盘符根目录（需预扫描与路径确认）
- WebP 压缩：默认 q95、method 4，保留 ICC、剥离 EXIF/GPS、应用方向
- 严格成功条件：输出更小、尺寸正确、无 EXIF、ICC 保留
- 完全重复合并：共享一份资产，写入 `.webp.alias.json`
- 相似分组：pHash + dHash，多带候选索引，基图中心贪心分组
- 差异存储：`IVD1` 容器、modular uint8 残差、zstd 流式压缩、收益门槛
- 差异展开：还原为无损 WebP，校验像素哈希
- 图片库：筛选、验证、导出、展开、移除库内副本、定位源文件
- 缩略图策略：可关闭缩略图生成；关闭后不影响压缩/哈希/分组/delta，已有缩略图不删除；可手动补齐缺失缩略图
- 库重定位：整个根目录移动后更新库内绝对路径；执行前自动备份 manifest，不移动/删除文件
- 完整性检查：只读检查数据库、资产、delta 依赖、sidecar/blob、缩略图与孤立文件；提供修复预览
- 数据库备份/恢复：备份 manifest.sqlite3；恢复前自动安全备份、校验来源根目录、原子替换并验证
- 断点续跑：识别未完成运行，验证已完成资产，只处理未完成/验证失败项，不新建运行记录
- 任务历史：按时间查看当前目录的运行记录、参数快照、成功/失败/跳过、压缩与差异节省
- 相似分组预览：主图 + 全成员缩略图横滑 + 蓝框选中 + 详情联动 + 灯箱
- 失败 / 跳过页：原因筛选、清理状态、定位与复制路径
- 安全清理：回收站 only、失败件哈希校验移动、跳过项不动、无永久删除回退
- 深色 / 浅色主题、高 DPI、帮助 (?) 与常驻示例说明

## 安全边界

- 成功与完全重复的源文件**只进入系统回收站**；回收站失败则保留源文件并报告。
- 失败原件在最终确认后移入 `failed/`，移动前后均校验 SHA-256。
- 跳过项与未确认项完全不动。
- 压缩与差异构建期间只读取源文件。
- 底图存在 delta 依赖时禁止直接移除；必须先展开。
- 盘符根目录需要预扫描、输入完整路径确认，清理前再次确认。
- 同一根目录使用 `QLockFile` 防止两个实例同时写入。

## 环境

- Windows 10 / 11 x64
- Python 3.13
- PySide6 6.11.1、Pillow 12.3.0、NumPy、zstandard、send2trash
- SQLite（Python 内置）

## 快速开始

```bat
run.bat          :: 无控制台启动
run_debug.bat    :: 保留控制台输出，便于排查
```

或：

```bat
.venv\Scripts\python.exe -m imgvault
```

应用日志：`%LOCALAPPDATA%\ImgVault\logs\imgvault.log`

## 数据布局

```text
<所选根目录>/
  compressed/
    <镜像源目录结构>/*.webp
    .imgvault/
      manifest.sqlite3
      blobs/ sidecars/ thumbs/ icc/ staging/ logs/
      app.lock
  failed/
    <镜像源目录结构>/失败原件
```

每个所选根目录对应一个独立图库，状态自包含在 `compressed/.imgvault/`。

## 测试

```bat
.venv\Scripts\python.exe -m pytest -q
```

测试使用临时目录与模拟回收站，不会触碰真实用户文件或真实盘符根目录。

## 构建

Nuitka standalone（需要 python.org 的 Python 3.13；Microsoft Store 版无法用于构建）：

```bat
build.bat
```

产物：`dist\ImgVault.dist\ImgVault.exe`。**分发时必须整个文件夹一起拷贝。**
详见 [BUILD.md](BUILD.md)。

## 发版约定

GitHub Actions 只在 **推送 `v*` 标签** 时自动构建并发布；普通分支提交不会触发：

```text
git tag v1.2.0
git push origin v1.2.0
```

工作流会：

1. 运行测试；
2. 校验标签与 `imgvault/__init__.py` 的 `APP_VERSION` 一致；
3. 使用 Nuitka 构建 Windows standalone；
4. 打包 `ImgVault-<version>-win64.zip` 与 SHA-256；
5. 创建 GitHub Release。

也支持在 Actions 页面手动 `workflow_dispatch` 补发当前版本。发版前请先提交并推送版本号变更。

## 文档

- [软件现状.md](软件现状.md)
- [开发计划.md](开发计划.md)
- [聚合图库架构方案.md](聚合图库架构方案.md)
- [CHANGELOG.md](CHANGELOG.md)
- [BUILD.md](BUILD.md)

## 当前状态

源码版本 1.2.0（阶段 2 开发中）。1.1.0 已发布：[Release v1.1.0](https://github.com/sicnutaolei/ImgVault/releases/tag/v1.1.0)，包含可配置缩略图与聚合图库架构方案。阶段 2 已完成图库重定位、完整性检查、数据库备份/恢复、断点续跑与任务历史第一版，59 项测试通过。聚合图库实施尚未开始。