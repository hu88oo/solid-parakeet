# voicekey — CMCC 蓝牙语音遥控器 → Linux 语音输入 / 指令 / 键盘

把中国移动（CMCC）蓝牙语音遥控器接到 Linux（KDE Wayland 实测）：
按住语音键说话，松手后自动完成「语音识别 → 文字输入到焦点窗口」或执行语音指令；
方向键 / OK / 返回 / 主页 / 菜单 / 音量键同时映射成标准键盘按键。

```
遥控器 ──BLE HID──> BlueZ(GATT) ──> 本守护进程
                                     ├─ G.722.1 解码 → SenseVoice ASR → 剪贴板/模拟粘贴
                                     ├─ 语音指令匹配（打开应用 / 音量 / 截屏 / 锁屏 …）
                                     └─ 按键映射 → uinput 虚拟键盘
```

## 功能

- **听写**：按住语音键说话 → 松手 → 0.1～0.3s 后文字自动输入到当前焦点窗口（同时进剪贴板）
- **语音指令**：`打开微信`、`打开终端`、`音量调到50`、`截屏`、`锁屏`、`搜索 天气`、`复制/粘贴/撤销`、`关闭窗口` 等
- **按键映射**：方向键（长按连发）、OK=Enter、返回=Esc、主页=Home、音量±
- **频道键**（CH+/CH-，即 HID PageUp/PageDown）：窗口轮巡，CH+ = Alt+Tab 前进、CH- = Alt+Shift+Tab 后退；停手约 0.9s 才确认，可循环全部窗口
- **防呆**：静音/低能量、幻觉文本、识别超时（>10s）、严重丢包会被丢弃并提示，不会误执行

## 依赖

- Linux + BlueZ（本项目用 D-Bus GATT 直接收流，**不需要** BlueZ HOG 正常工作）
- Python 3 + `python3-dbus` + PyGObject（`gi`）
- KDE Plasma（Wayland）：用于活动窗口识别和 KWin 脚本；非 KDE 会退化为统一 Ctrl+V
- `sherpa-onnx` + SenseVoice 模型（默认 ASR，中文短句准确、亚秒级）
- whisper.cpp（可选，兜底 ASR）
- 系统工具：`spectacle`、`wpctl`（PipeWire）、`notify-send`、`gtk-launch`、`wl-copy`/`klipper`

## 安装

```bash
git clone https://github.com/hu88oo/solid-parakeet.git
cd solid-parakeet
./install.sh            # 装到 ~/opt/voicekey，生成并启用 systemd user 服务
```

`install.sh` 会尽量自动完成：编译 G.722.1 解码器、编译 sherpa-onnx worker、下载 SenseVoice 模型（hf-mirror）。
它**不会**动系统配置，最后会打印需要你手动执行的两条 sudo 命令。

### 一次性系统配置（必需）

1. 允许普通用户写 `/dev/uinput`（按键/组合键注入）：

```bash
echo 'KERNEL=="uinput", MODE="0666"' | sudo tee /etc/udev/rules.d/99-uinput.rules
sudo modprobe uinput
sudo udevadm control --reload-rules && sudo udevadm trigger /dev/uinput
```

2. BlueZ 允许对插件已占用的 GATT 服务写入（遥控器的麦克风开关是 HID Output Report）：

```bash
sudo sed -i 's/^#\?ExportClaimedServices.*/ExportClaimedServices = read-write/' /etc/bluetooth/main.conf
sudo systemctl restart bluetooth
```

### 模型下载（install.sh 已包含，也可手动）

```bash
BASE=https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main
mkdir -p /mnt/e/opt/sherpa-onnx/sense-voice
curl -L -C - -o /mnt/e/opt/sherpa-onnx/sense-voice/model.int8.onnx "$BASE/model.int8.onnx"
curl -L -C - -o /mnt/e/opt/sherpa-onnx/sense-voice/tokens.txt      "$BASE/tokens.txt"
```

## 使用

```bash
systemctl --user status voicekey      # 状态
systemctl --user restart voicekey     # 改配置后重启
journalctl --user -u voicekey -f      # 日志
```

- 听写：按住语音键说话 → 松手 → 文字进焦点
- 指令：`打开 <应用名>`（自动在 .desktop 里搜索），或直接说应用名（`微信`、`terminal`）
- 按住不说话：提示「声音太轻」并丢弃

## 配置

- `~/.config/voicekey/config.json`
  ```json
  {
    "mac": "",                 // 留空自动识别名字含 CMCC / Voice_Remote 的设备
    "asr": "auto",             // auto | sherpa | whisper
    "autopaste": true,         // false = 只复制到剪贴板
    "sv_worker": "~/opt/sherpa-onnx/bin/sv_worker",
    "sv_tokens": "/mnt/e/opt/sherpa-onnx/sense-voice/tokens.txt",
    "sv_model":  "/mnt/e/opt/sherpa-onnx/sense-voice/model.int8.onnx",
    "whisper": "~/opt/whisper.cpp/build/bin/whisper-cli",
    "whisper_model": "/mnt/e/opt/whisper/models/ggml-small.bin"
  }
  ```
- `~/.config/voicekey/commands.json` — 语音指令表（`say` / `regex` / `run` / `combo` / `key`），改完即生效
- `~/.config/voicekey/keymap.json` — 遥控器按键 → Linux keycode / 组合动作映射：
  ```json
  {
    "keyboard": { "0x52": 103, "0x51": 108, "0x50": 105, "0x4F": 106 },
    "consumer": { "0x41": 28, "0x224": 1, "0x223": 102, "0xE9": 115, "0xEA": 114 },
    "repeat": [103, 105, 106, 108],
    "keyboard_action": { "0x4b": "win_next", "0x4e": "win_prev" }
  }
  ```
  参考 `keymap.example.json`。把 `keyboard_action` 里两项对调即可反向；删掉后加 `"0x4B": 104, "0x4E": 109` 可恢复成普通 PageUp/PageDown。

## 目录

```
voicekey.py          守护进程（BLE / 解码 / ASR / 指令 / 按键）
commands.py          指令匹配与默认指令表
keyinject.py         uinput 虚拟键盘
kwin_active.js       KWin 脚本：上报当前焦点窗口类型（供自动粘贴选择 Ctrl+V / Ctrl+Shift+V）
keymap.example.json  按键映射示例（含频道键窗口轮巡）
src/decode_main.c    G.722.1 解码 CLI（GPL-2.0，来自社区逆向项目）
src/build.sh         编译解码器（拉取 libg722_1）
src/sv_worker.c      sherpa-onnx 常驻识别 worker（模型只加载一次）
systemd/             用户服务模板
udev/99-uinput.rules uinput 权限规则
```

模型、`decode`、`sv_worker` 二进制不入库（见 `.gitignore`）。

## 已知限制

- 遥控器 HID Report Map 畸形：BlueZ HOG / Windows 都建不出输入设备，所以按键与音频都走本项目的用户态 GATT 实现
- 遥控器固件只上报 方向/OK/返回/主页/菜单/音量；静音、播放暂停等键不一定有蓝牙数据
- 遥控器同时连电视/手机会抢链路，用前请断开
- 自动粘贴依赖剪贴板：KDE 用 klipper D-Bus（不抢焦点），其他环境回退 wl-copy
- 密码框等敏感场景可能被粘贴进去，注意焦点

## 致谢

- [jackielozet/cmcc-voice-remote-bridge](https://github.com/jackielozet/cmcc-voice-remote-bridge)、[miaolink/CMCC_Voice_Remote_VibeCoding](https://github.com/miaolink/CMCC_Voice_Remote_VibeCoding)：G.722.1 / ICO 解白化协议逆向
- [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 与 SenseVoice
- [linuxsch/libg722_1](https://github.com/linuxsch/libg722_1)
