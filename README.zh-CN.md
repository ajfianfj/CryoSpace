# CryoSpace

**256G 固态也能装下想玩的大作，而且不会让任何东西变慢。**

[English](README.md)

一台没维护过的 Windows 往往占掉 70~100G，256G 的硬盘只够装一款 3A 大作。CryoSpace 找出可以安全腾出的空间，用大白话解释每一项，并换算成你真正关心的数字：**还能再装几款游戏**。

```text
> cryospace scan --drive C
C 盘 · 总容量 214.5 G，剩余 47.0 G

【放心删】 11.3 G
  ☑ 用户临时文件  5.2 G
  ☑ Python 包下载缓存  4.4 G
  ...
【透明压缩】 8.6 G
  ☑ 压缩已安装的软件  8.6 G（估算）

默认勾选可腾出 19.8 G → 还能再装 1 款大作
（只检测，没有删除或改动任何文件）
```

## 进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 只读扫描 + "还能装几款" | ✅ 完成 |
| 2 | 执行清单（清理与系统项，能撤销的提供撤销） | ✅ 完成 |
| 3 | Steam 集成：云存档检查、"装新游戏帮我腾地方" | ✅ 完成 |
| 4 | 游戏与软件的透明压缩、防满盘 | ✅ 完成 |
| 5 | 图形界面、打包好的 exe | 计划中 |

## 实测：为什么压缩反而更快

CryoSpace 使用 Windows 自带的透明压缩（WOF，和 `compact.exe` 是同一套机制），文件位置不变，打开方式不变。我们在 NVMe 上用 8 线程冷读取实测：

| 软件 | 节省（XPRESS16K） | 加载时间 |
|---|---|---|
| Microsoft Office | 56% | **快 16%** |
| VS Code | 54% | **快 17%** |
| Edge | 38% | **快 19%** |
| Windows Kits | 62% | **快 28%** |

少读的硬盘数据比解压花的时间更多。LZX 多省约 8 个百分点，但慢 24%~59%，所以在需要速度的地方不用它。

实话实说：多数 3A 大作已经自带压缩（40G 以上游戏的节省中位数约 7%），大作的空间主要靠清理，而不是压缩。完整数据见 [docs/spikes/2026-11-14-algo-bench.md](docs/spikes/2026-11-14-algo-bench.md)。

## 和 CompactGUI 有什么不同

[CompactGUI](https://github.com/IridiumIO/CompactGUI) 是很好的压缩工具。CryoSpace 关注的是**给游戏腾空间**：

- 完整的可腾出空间清单（缓存、着色器缓存、休眠文件、Windows.old、WinSxS……），每项都有解释，不勾选就不会动。
- 把腾出的空间换算成"还能再装几款"。
- （计划中）按这台电脑实测加载速度自动选压缩算法，并防止硬盘被写满。

## 压缩与防满盘

- **软件**：选"更快"用 XPRESS16K；选"更小"用 LZX，但如果读完整个软件会多花 1 秒以上就改用 XPRESS16K。
- **游戏**：在你这台电脑上逐款测速。复制一部分文件，在副本上分别试各种算法，用 8 线程不经缓存读取计时；
  在加载最多慢 5%（更快）或 10%（更小）的前提下选最省空间的一种。预计省不到 3% 的游戏直接跳过；压缩后再测一次，变慢就自动还原。
- 绝不碰：Windows 本身、驱动、反作弊、杀毒软件、经常自动更新的浏览器和聊天软件、正在运行的程序、Steam 正在更新的游戏。
- **防满盘**：1G 救急空间（不能关闭）；用户级的每日检查（空间紧张时每小时一次），会补压更新后变大的软件、
  压缩你自己文件夹里最久没用的软件，其余情况只发通知，从不删除任何东西。磁盘完全满了时用 `cryospace emergency` 一步步释放。
- 一切都能撤销：`cryospace decompress --all`。

## 使用

需要 Windows 10/11 和 Python 3.11+。

```powershell
pip install git+https://github.com/OWNER/CryoSpace
cryospace scan                 # 默认扫描 Steam 库所在的盘
cryospace scan --drive C --lang zh
cryospace scan --deep          # 额外测量 WinSxS（需要几分钟和管理员权限）
cryospace scan --json report.json
cryospace clean --defaults --dry-run   # 演练：看默认勾选的项目会做什么
cryospace clean --items pip-cache,hiberfil-reduced
cryospace undo                 # 撤销缩小休眠文件 / 压缩系统文件
cryospace make-room https://store.steampowered.com/app/2358720/   # 也可以填游戏编号或 130G
cryospace compress --software          # 或 --game 2358720、--games
cryospace decompress --all             # 全部解压
cryospace status                       # 压缩了什么、反弹余量、保护状态
cryospace settings --mode smaller      # 也可 --override game:70=never、--rebound-margin off
cryospace protect on                   # 开启每天检查
cryospace emergency                    # 磁盘满了时紧急释放空间
```

双击 `CryoSpace.exe` 会扫描 C 盘并显示带编号的清单：输入编号勾选，回车开始清理。需要管理员权限的项目只弹一次授权窗口。

输出被管道传给别的命令时使用 UTF-8。在 Windows PowerShell 5 里，请先运行 `[Console]::OutputEncoding = [Text.Encoding]::UTF8`，否则中文会乱码（PowerShell 7 和 Windows Terminal 不需要）。

用管理员身份打开终端运行，可以测量还原点、`C:\Windows\Temp` 等更多项目。

## 安全规则

- 扫描全程只读；清理只动你勾选的项目，而且只删扫描测量过的文件夹里的旧文件（不跟随链接）。
- 系统项目只用 Windows 官方工具（powercfg、compact、DISM、磁盘清理）。
- "全选"不包括着色器缓存。
- 绝不删除游戏文件。卸载游戏一律通过 Steam 自己的卸载窗口，并且先检查云存档：没有确认同步的游戏需要再次确认，还可以先把存档复制一份。
- 永久性操作都会标注，并且默认不勾选。

## 许可证

GPL-3.0-or-later。
