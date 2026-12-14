# Google Ads 文案助手

在 Google Ads Editor 里选中自适应搜索广告或 PMax 素材资源组，用快捷键打开助手。助手读取当前文案，生成短标题、长标题和广告描述。你勾选后点「应用」，修改会进入编辑器的本地数据。检查无误后，再由你自己决定是否发布。

助手不会按发布快捷键。

## 运营人员安装

从 `dist/` 取对应系统的文件，连同 `使用说明.txt` 一起分发。不需要安装 Python，也不需要打开终端。

- Windows 10/11 x64：双击 `Google Ads 文案助手-Windows-x64.exe` 安装，然后使用桌面快捷方式。助手在启动、返回窗口、读取和应用前检查编辑器的运行权限。若编辑器权限更高，请保存工作并以普通方式重开编辑器，可点「打开编辑器属性」检查兼容性设置，或点「检查权限」复查。无需以管理员身份运行助手。
- Mac（Apple 芯片和 Intel）：解压 `Google Ads 文案助手-Mac.zip`，把 `.app` 拖到「应用程序」后打开。启动时会自动检测权限，按提示打开「辅助功能」以读取和写回广告；需要全局快捷键时再允许「输入监控」。返回助手会自动复查，也可点右上角「检查权限」。若未生效，请退出并重新打开助手。

这是内部构建，Windows 未做发布者签名，Mac 仅做本地签名，未公证。系统可能提示无法验证来源。两端均需另行安装 Google Ads Editor 才能读取或写回广告。详细步骤见 [使用说明](release/使用说明.txt)。

## 从源码运行

需要 Python 3.9 及以上，并且带 Tk。macOS 上 Homebrew 的 Python 经常没有 Tk，入口脚本会自动改用系统或 python.org 的 Python，并把依赖安装到那个解释器。

```bash
python3 start.py
```

Windows 可以用：

```bat
py -3 start.py
```

第一次在 macOS 上使用快捷键或写回编辑器时，到「系统设置 → 隐私与安全性 → 辅助功能」，允许运行它的终端或 Python。

## 使用

1. 打开 Google Ads Editor 并进入账户。
2. 选中要优化的广告，或 PMax 素材资源组。
3. 按 `Control+Option+A`（Mac）或 `Ctrl+Alt+A`（Windows）。也可以点「读取当前选中」。
4. 助手读取这一行；如果本机已经下载过账户，会用本地库把标题和描述补全。
5. 在「AI 设置」里填写 OpenAI 兼容接口的地址、密钥和模型，点「保存」，再点「生成文案」。模型填 `mock` 时不联网，只生成示例。
6. 勾选要使用的短标题、长标题和描述，必要时直接改字。
7. 点「应用」。macOS 上的 PMax 直接修改右侧已选中的素材资源组：请在列表显示「广告系列」列，并只选中目标素材资源组。即使「粘贴文字」置灰也不走导入，不会自动保留或拒绝其他建议。其他写回流程在需要时使用编辑器的「从文本导入」。
8. 回到 Google Ads Editor 检查，然后自己保存并决定是否发布。

短标题、长标题和描述跟随广告正文的主要语言，不受广告系列名称或模板语言影响。助手会过滤书写系统明显不符的候选（如阿拉伯语广告返回英文）；如果整批都不符，会再请求一次，仍不符则提示重试。使用相同字母的不同语言由模型区分，应用前请核对。

生成文案时，助手会把广告信息与全部 12 个 LILYSILK 品类模板一起发给 AI，由 AI 判断是否使用模板及使用哪一个；本地不做品类匹配。选中模板时，助手按原文语言加入一条固定优惠描述：枕套用 `Sleep50`（第二件真丝枕套 50% 折扣），其余模板用 `Silk20`（20% 折扣）。没有对应语言的固定优惠时会提示并跳过，不插入英文。未选模板时不自动添加优惠。`mock` 模式不调用 AI，也不选模板，外语广告仅展示原文示例。

应用方式还可以换成：

- 只复制导入文本：不自动按键，剪贴板里是编辑器能识别的表格。
- 写入本地数据库：必须先完全退出编辑器。程序会先备份 `ape_账号.db`，再按它实际的列名更新标题和描述。认不出列时会停下来，不会乱写。

## 配置

实际配置在用户目录，不在项目里：

- macOS：`~/.ads-ai-assistant/config.json`
- Windows：`%APPDATA%\ads-ai-assistant\config.json`

字段示例见 `config.example.json`。多个账户时，把 `account_db` 设成要读取的那个 `ape_账号ID.db`。

## 重新打包（开发人员）

在 Mac 上使用带 Tk 的 python.org 通用版 Python 3.10+ 和 NSIS（`brew install makensis`）。打包使用 `ads_assistant/__main__.py` 直接启动窗口，跳过 `start.py` 中寻找解释器和安装依赖的逻辑。

```bash
python3 -m venv .venv-pack
.venv-pack/bin/python -m pip install -r release/requirements.txt
.venv-pack/bin/python release/build.py
```

可以在最后一条命令后加 `mac` 或 `windows` 单独构建。首次构建 Windows 包时需要联网下载带 Tk 的 x64 运行库，缓存于 `build/win-python/`。分发文件输出到 `dist/`，不包含本机用户配置。

## 测试

```bash
python3 -m unittest discover -s tests
```
