# SPEAKWORD

**不背单词，用规律猜词。** 给中文母语、会一点英语的外语初学者用的划卡小游戏，目前有两种语言：

| 语言 | 名字 | 内容 |
|---|---|---|
| 德语 | [Wortwahl](de/) | 13 节规律课、126 个测试词，109 个常用词 |
| 马来语 | [Pilih Kata](ms/) | 9 节规律课、90 个测试词，114 个常用词 |

多数背词软件让你一个一个记单词。这个游戏先教你一条规律，再让你用它去猜从没学过的词，比如：

- 德语：英语 `t` 常对应德语 `z`、`ss`（water → **Wasser**）；以 `-ung` 结尾的名词几乎都是 **die**
- 马来语：英语 `-tion` 变成 `-si`（information → **informasi**）；动词前缀 meN- 会吞掉首字母（tulis → **menulis**）

每课都藏着一两个例外“陷阱”，提醒你规律不是万能的。猜过的词会自动进入间隔复习，过一段时间换个考法再出现。

## 怎么玩

把卡片划向正确答案的一边。每种语言还有一个三选一的问题，左、右、上划作答：

- 德语：名词的词性 **der / die / das**
- 马来语：量词 **seorang**（人）/ **seekor**（动物）/ **sebuah**（物品）

电脑上可以用 ← → ↑ 键作答，空格重听，回车继续。进度保存在浏览器本地，可以在“设置与进度”里导出和导入。

## 运行

纯静态网页，不需要安装任何东西：

- 在线：部署到 GitHub Pages 后打开链接，首页选择语言
- 本地：在仓库根目录运行 `python3 -m http.server`，然后打开 `http://localhost:8000`
- 局域网：在仓库根目录运行 `python3 -m http.server 8810 --bind 0.0.0.0`（防火墙要放行这个端口），同一网络里的手机和电脑打开 `http://<这台机器的 IP>:8810`。每个人的进度存在自己的浏览器里，互不影响
- Windows 上用 `python tools/serve.py 8810`：Windows 常把 `.js` 标成 text/plain，浏览器会拒绝注册离线缓存

### 加到手机桌面

首页底部有「加到手机桌面」的说明。加好以后点图标全屏打开，直接进入上次玩的语言。

- 通过 HTTPS（例如 GitHub Pages）或在本机 `localhost` 打开时，`sw.js` 会把打开过的页面和播放过的发音缓存起来，没网也能玩。
- 通过局域网的 `http://` 地址打开时，浏览器不允许离线缓存：图标照样能加，但必须连着那个网络才能打开。
- 图标由 `tools/make_icons.py` 生成（需要 Pillow），放在 `icons/`。

## 项目结构

```
index.html              选择语言的入口页
engine/
  app.js                游戏引擎（所有语言共用）
  style.css             样式
  template.html         各语言页面的模板
de/  ms/                每种语言一个文件夹
  data/lang.json        语言设置：名称、三选一问题、发音
  data/words.json       常用词（手写）
  data/rules.json       规律课（手写）
  index.html            由模板生成
  words.js  rules.js    由 data/ 生成
  audio/<音色>/          生成的发音
tools/
  build.py              检查数据、生成发音和页面
  qwen_tts.py           阿里云 Qwen 语音合成客户端
```

## 修改内容

改完某种语言的 `data/` 后重新生成：

```bash
pip install -r tools/requirements.txt
python3 tools/build.py de --voices-dir voices     # 德语（Piper 音色放在 voices/）
python3 tools/build.py ms                         # 马来语
```

生成前会先检查数据：重复的 id、意思相同的两个词、拼错的词性或量词、缺字段的测试词，都会直接报错。只改了文字、不需要新发音时加 `--no-audio`；删掉词以后，用 `--prune` 清理不再使用的发音文件。生成的页面和脚本会带上文件内容的指纹，浏览器不会用到旧版本。

### 加一种新语言

1. 新建一个语言文件夹，写好 `data/lang.json`、`data/words.json`、`data/rules.json`（可以照抄 `de/` 或 `ms/` 的格式）。
2. 在 `lang.json` 的 `klass` 里定义这门语言的三选一问题：用哪个字段、三个选项的标签，以及标签是否要显示在词前面（德语的冠词要，马来语的量词不要）。
3. 运行 `python3 tools/build.py <文件夹名>`，再在根目录的 `index.html` 里加一个入口。

### 规律课的测试词类型

| type | 考什么 | 主要字段 |
|---|---|---|
| `cognate` | 从英语推断 | `en`、`word`、`wrong` |
| `compound` | 从组成部分猜意思 | `word`、`parts`、`zh`、`wrong` |
| `form` | 选出正确的词形（复数、加前缀后） | `q`、`word`、`wrong` |
| `class` | 三选一（词性或量词） | `word`、词性或量词字段 |
| `cclass` | 复合词的三选一，看最后一部分 | `word`、`parts`、词性字段 |

带 `trap` 字段的测试词是例外，答完后会显示这段解释。

### 发音引擎

每个音色在 `lang.json` 的 `voices` 里指定一种引擎：

- `piper`：本地 Piper 模型
- `mms`：Meta MMS，第一次运行时从 Hugging Face 下载
- `qwen`：阿里云 Qwen-Audio-TTS，需要 API 密钥，读取方式见 `tools/qwen_tts.py`。密钥不要放进仓库。

## 说明

- 规律描述的是“大多数情况”。测试词特意挑选了符合规律的词，例外单独标成陷阱。
- 词表、规律和中文说明由 AI 辅助编写，没有经过母语者审校，发现错误欢迎提 issue。
- 所有发音都是 AI 合成的，不是真人录音。

## 许可

代码和内容使用 [MIT 许可证](LICENSE)。发音文件另有来源：

- `de/audio/`：由 [Piper](https://github.com/OHF-Voice/piper1-gpl)（GPL-3.0，只作为生成工具使用）合成。男声 thorsten，录音来自 [Thorsten-Voice](https://github.com/thorstenMueller/Thorsten-Voice)（CC0）；女声 kerstin，录音来自 [OHF-Voice voice-datasets](https://github.com/OHF-Voice/voice-datasets)（CC0），模型在 Hi-Fi TTS 英语音色的基础上训练。
- `ms/audio/`：**AI 合成语音**，由阿里云百炼的通义 Qwen-Audio-TTS 生成（模型 `qwen-audio-3.1-tts-flash`，马来语音色 Bayu），通过付费调用生成，音频中嵌入了阿里云的 AI 生成内容隐式标识。按阿里云的服务条款，平台不主张对生成内容的知识产权，随本项目以 MIT 许可证发布。不得将这些音频用于冒充真人或误导他人。
