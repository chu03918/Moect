![极度建议更新](https://raw.githubusercontent.com/mofan6/Moect/v2.2.2/docs/images/update-222.svg)

- **会话导出**　修复部分群聊引用空白、合并转发缺少明细的问题。改进本地图片匹配，增量导出时可补齐更清晰的图片。
- **朋友圈**　图片和视频从最新一条开始连续编号，同一条按画面顺序排列。修复部分视频已在微信缓存却无法导出的问题。
- **年报**　个人、双人和群聊年报优先显示上一年，也可以选「最近一年」，从生成时刻往前回看一年。
- **插件**　插件可以独立更新。语义检索和中文转写更新时会优先复用本机已有的模型文件，减少重复下载。

**升级提醒**　升级前请退出旧版，保留原有配置和缓存。首次升级后，部分插件需要在「插件」页重新下载。安装新版插件后，请勿在同一台电脑上交替使用新旧版 Moect，以免旧版无法识别插件。

### 下载

| 系统 | 安装包或便携版 |
| --- | --- |
| Windows x64 | 安装版 [Moect-2.2.2-Setup-x64.exe](https://github.com/mofan6/Moect/releases/download/v2.2.2/Moect-2.2.2-Setup-x64.exe) · 便携版 [Moect-2.2.2-Windows-x64.zip](https://github.com/mofan6/Moect/releases/download/v2.2.2/Moect-2.2.2-Windows-x64.zip) |
| Mac · Apple Silicon（M 系列） | [Moect-2.2.2-macOS-arm64.zip](https://github.com/mofan6/Moect/releases/download/v2.2.2/Moect-2.2.2-macOS-arm64.zip) |
| Mac · Intel | [Moect-2.2.2-macOS-x86_64.zip](https://github.com/mofan6/Moect/releases/download/v2.2.2/Moect-2.2.2-macOS-x86_64.zip) |
| Linux x86_64 | Debian / Ubuntu [Moect-2.2.2-Linux-amd64.deb](https://github.com/mofan6/Moect/releases/download/v2.2.2/Moect-2.2.2-Linux-amd64.deb) · 便携版 [Moect-2.2.2-Linux-x86_64.tar.gz](https://github.com/mofan6/Moect/releases/download/v2.2.2/Moect-2.2.2-Linux-x86_64.tar.gz) |

Mac 需要 macOS 14 或更高版本。在苹果菜单的「关于本机」中查看芯片，M 系列选 Apple Silicon，Intel 选 x86_64。解压后把 `Moect.app` 拖进「应用程序」。应用使用临时签名，尚未经过 Apple 公证。

Mac 和 Linux 使用本地已解密的电脑备份，Mac 也支持未加密的 iPhone 访达备份。

[Windows 源码](https://github.com/mofan6/Moect/tree/v2.2.2) · [Mac 源码](https://github.com/mofan6/Moect/tree/6a8eb602967fad9a3d79141fde75cf20cc803fbe) · [Linux 源码](https://github.com/mofan6/Moect/tree/5a16939816fdb31c749b5a3a9d447a7eaef7b2d9) · [SHA-256 校验值](https://github.com/mofan6/Moect/releases/download/v2.2.2/SHA256SUMS.txt)
