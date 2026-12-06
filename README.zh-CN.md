# CryoSpace

**256G 固态也能装下想玩的大作，而且不会让任何东西变慢。**

[English](README.md)

![CryoSpace 演示](docs/images/demo.gif)

一台没维护过的 Windows 往往占掉 70~100G，256G 的硬盘只够装一款 3A 大作。

CryoSpace 找出可以安全腾出的空间，用大白话解释每一项，再换算成你真正关心的数字：**还能再装几款游戏**。

## 下载

在 [Releases](https://github.com/ajfianfj/CryoSpace/releases) 下载最新的 `CryoSpace-x.y.z.zip`，解压后双击 `CryoSpace.exe` 就能用。

不用安装，不用注册账号。除非你自己开启"每天检查"，否则不会在后台运行任何东西。

> 程序还没有数字签名，Windows 可能弹出"Windows 已保护你的电脑"。点"更多信息"→"仍要运行"即可。

## 能做什么

| | |
|---|---|
| ![首页](docs/images/home-zh-light.png) | **看清空间去哪了。** 一条占用条分出系统、游戏、可清理和剩余空间，再给你一个数字：安全清理后还能再装几款大作。 |
| ![腾地方](docs/images/make-room-checklist-zh-light.png) | **要装新游戏？先帮你腾地方。** 粘贴 Steam 商店链接（或者直接输入大小），CryoSpace 查出游戏需要多少空间、再多留 10%，只预先勾选安全、可撤销的项目；永久性的项目只给建议，绝不替你勾选。 |
| ![清单](docs/images/checklist-zh-light.png) | **一份清单，而不是黑箱。** 包括临时文件、更新残留、着色器缓存、休眠文件、还原点、Windows.old、WinSxS，以及久未游玩的游戏。每一项都写明它是什么、删掉会怎样，不勾选就绝不会动。压缩在这里只有一行：一键压缩这个盘上的软件、Steam 游戏和你添加的文件夹，下面的按钮可以选哪些不压缩。 |
| ![压缩](docs/images/compress-zh-light.png) | **一键压缩，先在你的电脑上测速。** 软件、Steam 游戏和你添加的任何文件夹（可以一次选多个）都用透明压缩，用起来和以前一模一样。每款游戏都先在你自己的硬盘上测速，保证加载不会明显变慢；不压缩白名单里的东西不会动。解压时如果空间不够，会先压缩别的东西腾出空间，还是不够就告诉你需要删掉多少。 |
| ![结果](docs/images/result-zh-dark.png) | **结果是实测出来的。** 实际腾出多少空间，按清理前后的剩余空间计算，不是估算。浅色和深色主题跟随 Windows 设置。 |

**装新游戏，帮我腾地方**：
- 粘贴 Steam 商店链接，或者直接填需要的大小。
- 程序会查出这款游戏要多大空间，再留 10% 余量。
- 算出还差多少，只自动勾选安全、能撤销的项目；永久性的只作为建议列出来。

## 实测：为什么压缩反而更快

CryoSpace 使用 Windows 自带的透明压缩（WOF，和 `compact.exe` 是同一套机制）。文件位置不变，打开方式也不变。

我们在 NVMe 固态硬盘上用 8 线程冷读取实测了常用软件：

| 软件 | 节省（XPRESS16K） | 加载时间 |
|---|---|---|
| Microsoft Office | 56% | **快 16%** |
| VS Code | 54% | **快 17%** |
| Edge | 38% | **快 19%** |
| Windows Kits | 62% | **快 28%** |

原因是少读的硬盘数据比解压花的时间更多。LZX 能多省约 8 个百分点，但会慢 24%~59%，所以只有你这台电脑的实测结果允许时才会用它。

实话实说：多数 3A 大作已经自带压缩，40G 以上游戏的节省中位数只有约 7%。大作的空间主要靠清理，而不是压缩。完整数据见 [docs/spikes/2026-11-14-algo-bench.md](docs/spikes/2026-11-14-algo-bench.md)。

## 怎么做到的

- **软件**：选"更快"用 XPRESS16K；选"更小"用 LZX，但如果读完整个软件会多花 1 秒以上，就改用 XPRESS16K。
- **游戏**：在你这台电脑上逐款测速。
  - 按大小加权抽样复制一部分文件，在副本上分别试各种算法，用 8 线程不经缓存读取计时。
  - 在加载最多慢 5%（更快）或 10%（更小）的前提下，选最省空间的一种。
  - 预计省不到 3% 的游戏直接跳过。
  - 压缩后再测一次，变慢就自动还原。
- **绝不碰**：Windows 本身、驱动、反作弊、杀毒软件、经常自动更新的浏览器和聊天软件、正在运行的程序、Steam 正在更新的游戏。
- **防满盘**：
  - 1G 救急空间，不能关闭。
  - 可选的用户级每日检查，空间紧张时改为每小时一次。它会补压更新后变大的软件、压缩你自己文件夹里最久没用的软件，其余情况只发通知，从不删除任何东西。
  - 磁盘完全满了时，紧急模式会一步步释放空间。

## 安全规则

- 扫描全程只读。清理只动你勾选的项目，而且只删扫描测量过的文件夹里的旧文件；不跟随链接，清理时会锁住正在处理的文件夹。
- 系统项目只用 Windows 官方工具：powercfg、compact、DISM、系统还原接口、磁盘清理。
- **绝不删除游戏里的任何文件。** 卸载游戏一律通过 Steam 自己的卸载窗口，并且先检查云存档。没有确认同步的游戏需要额外勾选确认，还可以先把存档复制一份。
- 永久性的项目都会标注、默认不勾选，执行前要勾选"我了解这些操作无法撤销"。"全选"不包括着色器缓存和卸载游戏。
- 每次最多只弹一次管理员授权。拿到管理员权限的程序会先核对计划，路径由它自己推导，不照搬计划里写的。

## 命令行

界面里的所有功能也都能用命令行完成：发布包里的 `cryospace-cli.exe`，或者用 pip 安装后的 `cryospace` 命令。

```powershell
cryospace scan                          # 看看能腾出多少（不改动任何东西）
cryospace clean --defaults --dry-run    # 演练：看默认勾选的项目会做什么
cryospace make-room https://store.steampowered.com/app/2358720/   # 也可以填游戏编号或 130G
cryospace compress --software           # 或 --game 2358720、--games
cryospace decompress --all              # 全部解压
cryospace status                        # 压缩了什么、反弹余量、保护状态
cryospace protect on                    # 开启每天检查
cryospace emergency                     # 磁盘满了时紧急释放空间
```

## 从源码构建

```powershell
python -m venv .venv
.venv\Scripts\pip install -e ".[gui,dev]"
.venv\Scripts\pytest                     # 400 多个测试，都不会碰你的真实文件
.venv\Scripts\cryospace-gui              # 运行图形界面
powershell -File packaging\build.ps1     # 打包 release\CryoSpace-x.y.z.zip
```

## 许可证

GPL-3.0-or-later。
