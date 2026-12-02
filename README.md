# Pilih Kata

**不背单词，用规律猜马来语。** 一个给中文母语、会一点英语的马来语初学者用的划卡小游戏。德语版见 [Wortwahl](https://github.com/Aprilmissmyth/wortwahl)。

多数背词软件让你一个一个记单词。Pilih Kata 先教你一条规律，再让你用它去猜从没学过的词，比如：

- 英语 `-tion` 变成马来语 `-si`：information → **informasi**
- 动词前缀 meN- 会吞掉首字母：tulis（写）→ **menulis**
- 复合词的中心词在前，和中文相反：kapal（船）+ terbang（飞）= **kapal terbang**（飞机）
- 量词和中文很像：**seorang** guru（一位老师），**seekor** kucing（一只猫），**sebuah** kereta（一辆车）

每课都藏着一个例外“陷阱”（station → **stesen**，不是 stasi），提醒你规律不是万能的。猜过的词会自动进入间隔复习，过一段时间换个考法再出现。

## 内容

- **9 节规律课，90 个测试词**
  - 从英语猜马来语：-tion → -si、-ity → -iti（印尼语是 -itas）、c/q/ph → k/k/f
  - 词根加词缀：meN- 吞音、peN-（做事的人）、-an（动作得到的东西）、ke-…-an（抽象名词）
  - 组词和量词：复合词中心词在前、seorang / seekor / sebuah
- **114 个常用词**，按遗忘规律安排复习，名词另外练量词
- 每个词都有发音
- 拼写采用马来西亚标准马来语（如 universiti、stesen），不是印尼语

## 怎么玩

把卡片划向正确答案的一边。量词题是左划 seorang（人）、右划 seekor（动物）、上划 sebuah（物品）。电脑上可以用 ← → ↑ 键作答，空格重听，回车继续。

进度保存在浏览器本地（localStorage），可以在“设置与进度”里导出和导入。

## 运行

纯静态网页，不需要安装任何东西：

- 在线：部署到 GitHub Pages 后直接打开链接
- 本地：在项目目录运行 `python3 -m http.server`，然后打开 `http://localhost:8000`

## 项目结构

```
index.html            页面
css/style.css         样式
js/app.js             游戏逻辑
js/words.js           由 data/words.json 生成
js/rules.js           由 data/rules.json 生成
data/words.json       词表和量词设置（手写）
data/rules.json       规律课内容（手写）
data/voices.json      发音模型设置
audio/                由 tools/build.py 合成的发音
tools/build.py        生成 js/*.js 和发音
```

## 修改内容

改完 `data/words.json` 或 `data/rules.json` 后重新生成：

```bash
pip install -r tools/requirements.txt
python3 tools/build.py
```

第一次运行会从 Hugging Face 下载语音模型。只改了文字、不需要新发音时，可以用 `python3 tools/build.py --no-audio`；删掉词以后，用 `--prune` 清理不再使用的发音文件。

`rules.json` 里每节课包含：`explain`（规律说明）、`examples`（例子）和 `tests`（测试词）。测试词的 `type` 可以是：

| type | 考什么 | 主要字段 |
|---|---|---|
| `cognate` | 从英语推马来语 | `en`、`word`、`wrong` |
| `compound` | 从组成部分猜意思 | `word`、`parts`、`zh`、`wrong` |
| `form` | 选出正确的词形（如加前缀后） | `q`、`word`、`wrong` |
| `class` | 选量词 | `word`、`cls` |

带 `trap` 字段的测试词是例外，答完后会显示这段解释。

## 说明

- 规律描述的是“大多数情况”。测试词特意挑选了符合规律的词，例外单独标成陷阱。
- 词表、规律和中文说明由 AI 辅助编写，没有经过马来语母语者审校，发现错误欢迎提 issue。
- 发音是合成的，不是真人录音。

## 许可

代码和内容使用 [MIT 许可证](LICENSE)。发音文件（`audio/` 目录）由 MMS 模型生成，按该模型的许可，以 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) 发布：可以自由分享和改编，但需署名，且不得用于商业用途。

## 致谢

- 发音由 Meta 的 [MMS](https://huggingface.co/facebook/mms-tts-zlm) 马来语语音合成模型（facebook/mms-tts-zlm，CC BY-NC 4.0）生成：Pratap et al., *Scaling Speech Technology to 1,000+ Languages*, 2023。
