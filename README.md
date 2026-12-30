<!-- markdownlint-disable MD041 -->
<div align="center">

<img alt="LOGO" src="logo.png" width="256" height="256" />

# MaaAshArms

基于全新架构的 灰烬战线 小助手。图像技术 + 模拟控制，解放双手  
由 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 强力驱动！  
<a href="https://github.com/melancholyFishAndWater/MaaAshArms" target="_blank" style="font-weight: bold;">🔗 本项目 GitHub 仓库</a><br>
🌟喜欢本项目就在仓库右上角点个星星吧🌟

</div>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white">
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-blueviolet">
  <a href="LICENSE"><img alt="license" src="https://img.shields.io/github/license/melancholyFishAndWater/MaaAshArms"></a>
  <br>
  <img alt="commit" src="https://img.shields.io/github/commit-activity/m/melancholyFishAndWater/MaaAshArms">
  <img alt="stars" src="https://img.shields.io/github/stars/melancholyFishAndWater/MaaAshArms?style=social">
  <img alt="downloads" src="https://img.shields.io/github/downloads/melancholyFishAndWater/MaaAshArms/total?style=social">
  <a href="https://mirrorchyan.com/zh/projects?rid=MaaAshArms" target="_blank"><img alt="mirrorc" src="https://img.shields.io/badge/Mirror%E9%85%B1-%239af3f6?logo=countingworkspro&logoColor=4f46e5"></a>
</p>

> [!Tip]  
>
> 本项目已发布 1.0.0 正式版，仍在持续开发，欢迎提交 PR 和 Issue。
>
> 快速下载并使用请看下方
>
> 加入 QQ 交流群请点击 [MaaAshArms 交流群](https://qm.qq.com/q/o2GyVpdSO6)

## ⚠️免责声明

> [!Note]
>
> 本软件为第三方工具，通过识别游戏画面模拟常规交互动作，简化《灰烬战线》的游戏玩法。本项目遵循相关法律法规。本项目旨在简化用户的重复性操作，不会破坏游戏平衡或提供不公平优势，也绝不会修改任何游戏文件或数据。
>
> 本项目自有资源与 agent 代码以 [MIT 许可](LICENSE) 开源发布、免费使用；发布包内置的 MXU 图形界面按上游 AGPL-3.0 分发，授权文本与对应源码见包内 `MXU-LICENSE` / `MXU-NOTICE`。本项目主要用于学习和交流，作者不鼓励将其用于任何商业或营利性目的。因使用本软件而产生的任何问题，均与本项目及开发者无关。

## ⚠️风险提示

> [!Caution]
>
> 根据《灰烬战线》游戏公平运营声明
>
> 禁止使用外挂、加速器，以及破坏游戏公平性的任何第三方软件，对于此类账号，我们将根据后台监控，定时扣除违规收益、冻结和封闭游戏账号的措施。
>
> **您应充分了解并自愿承担使用本工具可能带来的所有风险。**

## 快速使用

点击前往下载：

- [GitHub](https://github.com/melancholyFishAndWater/MaaAshArms/releases/latest)
- [Mirror酱](https://mirrorchyan.com/zh/projects?rid=MaaAshArms)

推荐使用MuMu模拟器12运行游戏。[点击查看模拟器支持情况](https://maa.plus/docs/zh-cn/manual/device/windows.html)。

### Android（实验性）

Android 构建改为 MaaFwApp APK，不再将 Android 原生库 ZIP 当作可安装客户端发布。支持范围为 Android 10+、灰烬战线 B 服、Shizuku 或 root、1280×720 后台虚拟屏幕；首次正式使用前仍需手机端验收。普通 ARM64 手机选择 `android-arm64-v8a` APK。

构建方式、签名 Secrets 与验收限制见 [Android 说明](https://github.com/melancholyFishAndWater/MaaAshArms/blob/main/Android/README.md)。Android GUI 使用 AGPL v3，原有任务资源和 agent 继续使用 MIT；组合分发及对应源码要求见 [Android 许可说明](https://github.com/melancholyFishAndWater/MaaAshArms/blob/main/Android/NOTICE.md)。

## 功能列表

> [功能介绍](https://github.com/melancholyFishAndWater/MaaAshArms/tree/main/docs/zh_cn/manual/introduction.md)

## 问题反馈

> 如您在使用过程中有任何问题，请提交 issue，并附上程序目录内的 `debug/` 文件夹。macOS 的 `debug/` 位于 `~/Library/Application Support/MXU/debug`。

## 鸣谢

### 核心框架

- [MaaFramework](https://github.com/MaaXYZ/MaaFramework)  
  基于图像识别的自动化黑盒测试框架 | An automation black-box testing framework based on image recognition

### UI 支持

- [MXU](https://github.com/MaaXYZ/MXU)：MaaFramework 的通用 GUI；当前桌面发布包唯一图形界面。MXU 按 AGPL-3.0 分发，授权文本与对应源码见包内 `MXU-LICENSE` / `MXU-NOTICE`
- [MaaFwApp](https://github.com/Aliothmoon/MaaFwApp)  
  MaaFramework 的通用 Android GUI | A general-purpose Android GUI for MaaFramework  
- ~~[MFAAvalonia](https://github.com/SweetSmellFox/MFAAvalonia)~~  
  ~~基于 Avalonia 的 MAAFramework 通用 GUI 项目 | A universal GUI project for MAAFramework based on Avalonia~~

### 项目借鉴

- [M9A](https://github.com/MAA1999/M9A)
  Android 构建与 Python agent 接入参考

### 参与早期测试的群友（不分先后）

HZCK、浮mo、wert、文浩、文梓II、竹和枫_Warspite、23457、乏味.、五点钟汉良、小鸟游哈基野、小鱼君19、隐藏用户名

### 开发者贡献

[![Contributors](https://contrib.rocks/image?repo=melancholyFishAndWater/MaaAshArms&max=1000)](https://github.com/melancholyFishAndWater/MaaAshArms/graphs/contributors)
