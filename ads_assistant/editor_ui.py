"""直接改编辑器里已经打开的广告输入框。

「粘贴文字」在有未确认更改时会变灰，快捷键打不开导入窗口。
右侧编辑区里的标题、描述框仍然可以改，而且改的是当前这条广告。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path


def apply_to_open_editor(headlines: list[str], long_headlines: list[str], descriptions: list[str]) -> str:
    """把文案写入当前打开的广告编辑区。

    返回 OK、NOFORM、MISSING … 或 MISMATCH …。
    非 macOS 一律视为没有这个编辑区。
    """
    if sys.platform != "darwin":
        return "NOFORM"
    script = build_fill_script(headlines, long_headlines, descriptions)
    path = _write_script(script)
    try:
        result = subprocess.run(
            ["osascript", str(path)],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "NOFORM"
    if result.returncode != 0:
        return "NOFORM"
    return (result.stdout or "").strip() or "NOFORM"


def paste_text_menu_state() -> str:
    """看「粘贴文字」能不能点。返回 enabled、disabled 或 missing。"""
    if sys.platform != "darwin":
        return "missing"
    script = """
tell application "Google Ads Editor" to activate
delay 0.2
tell application "System Events"
  tell process "Google Ads Editor"
    set state to my menuState("账号", "导入", "粘贴文字…")
    if state is "missing" then set state to my menuState("Account", "Import", "Paste text...")
    return state
  end tell
end tell

on menuState(barName, parentName, itemName)
  try
    tell application "System Events" to tell process "Google Ads Editor"
      set mi to menu item itemName of menu 1 of menu item parentName of menu 1 of menu bar item barName of menu bar 1
      if enabled of mi then return "enabled"
      return "disabled"
    end tell
  on error
    return "missing"
  end try
end menuState
"""
    path = _write_script(script)
    result = subprocess.run(["osascript", str(path)], capture_output=True, text=True, timeout=20, check=False)
    state = (result.stdout or "").strip()
    if state in {"enabled", "disabled", "missing"}:
        return state
    return "missing"


def build_fill_script(headlines: list[str], long_headlines: list[str], descriptions: list[str]) -> str:
    slots = _slots(headlines, long_headlines, descriptions)
    checks = [
        f'if foundText does not contain {_apple("|" + slot_id + "|")} then return {_apple("MISSING " + slot_id)}'
        for slot_id, _text, _aliases, _label_index in slots
    ]
    probes = []
    writes = []
    label_lines = []
    value_lines = []
    for slot_id, text, aliases, label_index in slots:
        names = " or ".join(f"probe is {_apple(alias)}" for alias in aliases)
        probes.append(
            f"""
try
  set probe to name of UI element {label_index} of form as string
on error
  set probe to ""
end try
if {names} then
else
  set indexOk to false
end if"""
        )
        writes.append(
            f"""
set fieldEl to UI element {label_index + 1} of form
{_paste_lines("fieldEl", _apple(text), _apple(slot_id))}"""
        )
        condition = " or ".join(f"nm is {_apple(alias)}" for alias in aliases)
        label_lines.append(f"if {condition} then set pendingId to {_apple(slot_id)}")
        value_lines.append(f"if pendingId is {_apple(slot_id)} then set desired to {_apple(text)}")
    probe_block = "\n".join(probes) if probes else "set indexOk to false"
    write_block = "\n".join(writes)
    labels = "\n            ".join(label_lines) or 'set pendingId to ""'
    values = "\n              ".join(value_lines) or 'set desired to ""'
    required = "\n    ".join(checks)
    return f"""
tell application "Google Ads Editor" to activate
delay 0.15
tell application "System Events"
  tell process "Google Ads Editor"
    set target to missing value
    repeat with w in windows
      set windowName to name of w as string
      if windowName contains "编辑器" or windowName contains "Editor" then set target to w
    end repeat
    if target is missing value then return "NOFORM"
    set form to missing value
    repeat with topEl in UI elements of target
      try
        if (role of topEl as string) is "AXSplitGroup" then
          set candidate to UI element 1 of UI element 1 of topEl
          if (count of UI elements of candidate) > 40 then set form to candidate
        end if
      end try
    end repeat
    if form is missing value then return "NOFORM"
    set savedClip to ""
    try
      set savedClip to the clipboard as text
    end try
    set foundText to ""
    set indexOk to true
    set probe to ""
    {probe_block}
    if indexOk then
      {write_block}
    else
      -- 版面和预期不一致时，只扫右侧编辑区，不再扫整个窗口。
      set pendingId to ""
      repeat with e in UI elements of form
        try
          set r to role of e as string
          if r is "AXStaticText" then
            set nm to name of e as string
            set pendingId to ""
            {labels}
          else if r is "AXTextField" and pendingId is not "" then
            set desired to ""
            {values}
            {_paste_lines("e", "desired", "pendingId")}
            set pendingId to ""
          end if
        end try
      end repeat
    end if
    try
      set the clipboard to savedClip
    end try
    if foundText is "" then return "NOFORM"
    {required}
    return "OK"
  end tell
end tell
"""


def _paste_lines(field_expr: str, desired_expr: str, slot_expr: str) -> str:
    """只在文字不同时粘贴。整页扫描和逐格回读会把编辑器卡死。"""
    return f"""set currentText to ""
try
  set currentText to value of {field_expr} as string
end try
if currentText is not {desired_expr} then
  set the clipboard to {desired_expr}
  set focused of {field_expr} to true
  delay 0.05
  keystroke "a" using command down
  delay 0.04
  keystroke "v" using command down
  delay 0.08
  set written to ""
  try
    set written to value of {field_expr} as string
  end try
  if written is not {desired_expr} then
    try
      set the clipboard to savedClip
    end try
    return "MISMATCH " & {slot_expr}
  end if
end if
set foundText to foundText & "|" & {slot_expr} & "|" """


def _slots(headlines, long_headlines, descriptions):
    slots = []
    for index, text in enumerate(headlines, start=1):
        # 右侧编辑区里，标题标签从第 8 项开始，每条隔 4 项。
        slots.append((f"h{index}", text, (f"标题 {index}", f"Headline {index}"), 8 + (index - 1) * 4))
    for index, text in enumerate(long_headlines, start=1):
        slots.append((f"l{index}", text, (f"长标题 {index}", f"Long headline {index}"), 0))
    for index, text in enumerate(descriptions, start=1):
        slots.append(
            (
                f"d{index}",
                text,
                (f"广告内容描述 {index}", f"说明 {index}", f"描述 {index}", f"Description {index}"),
                69 + (index - 1) * 4,
            )
        )
    return slots


def _apple(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _write_script(script: str) -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".applescript", encoding="utf-8", delete=False)
    handle.write(script)
    handle.close()
    return Path(handle.name)
