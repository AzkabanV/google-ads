# Google Ads 文案助手

在 Google Ads Editor 里选中自适应搜索广告或 PMax 素材资源组，用快捷键打开助手。助手读取当前文案，生成短标题、长标题和广告描述。你勾选后点「应用」，修改会进入编辑器的本地数据。检查无误后，再由你自己决定是否发布。

助手不会按发布快捷键。

## 安装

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

1. 点「打开编辑器」，或自己打开 Google Ads Editor 并进入账户。
2. 选中要优化的广告，或 PMax 素材资源组。
3. 按 `Control+Option+A`（Mac）或 `Ctrl+Alt+A`（Windows）。也可以点「读取当前选中」。
4. 助手读取这一行；如果本机已经下载过账户，会用本地库把标题和描述补全。
5. 点「生成文案」。在「设置」里填写 OpenAI 兼容接口的地址、密钥和模型。模型填 `mock` 时不联网，只生成示例。
6. 勾选要使用的短标题、长标题和描述，必要时直接改字。
7. 点「应用」。macOS 上的 PMax 直接修改右侧已选中的素材资源组：请在列表显示「广告系列」列，并只选中目标素材资源组。即使「粘贴文字」置灰也不走导入，不会自动保留或拒绝其他建议。其他写回流程在需要时使用编辑器的「从文本导入」。
8. 回到 Google Ads Editor 检查，然后自己保存并决定是否发布。

应用方式还可以换成：

- 只复制导入文本：不自动按键，剪贴板里是编辑器能识别的表格。
- 写入本地数据库：必须先完全退出编辑器。程序会先备份 `ape_账号.db`，再按它实际的列名更新标题和描述。认不出列时会停下来，不会乱写。

## 配置

实际配置在用户目录，不在项目里：

- macOS：`~/.ads-ai-assistant/config.json`
- Windows：`%APPDATA%\ads-ai-assistant\config.json`

字段示例见 `config.example.json`。多个账户时，把 `account_db` 设成要读取的那个 `ape_账号ID.db`。

## 测试

```bash
python3 -m unittest discover -s tests -t .
```
