# 学习通和英华刷课工具

可视化网课学时加速工具（Windows 桌面端，pywebview + 原生 HTML/CSS/JS）。

设计目标：**打开就能用，点一下开始，一眼知道还要多久。** 所有可调参数只留一个「同时开几节」，其余固定为实测最快值。

## 下载

**[⬇ 下载 学习通和英华刷课工具（最新版 exe）](https://github.com/sigmababy523/yinghua-xuetang-shuake/releases/latest)**

发布资产文件名 `yinghua-xuetang-shuake-v2.0.0.exe`。单文件 exe，无需安装 Python；下载后放到任意可写目录双击运行。账号和密码只保存在你的电脑上（Windows DPAPI 加密），第一次运行是空账号列表，自己填自己的。

![界面](docs/screenshot.png)

## 支持的平台

同一套界面跑两种平台，账号里选平台即可混着加：

| 平台 | 加速原理 | 默认并发 |
| --- | --- | --- |
| 英华学堂 / 套壳平台 | 学时被「记录创建以来的真实经过时间」封顶，只能靠多节点并行压墙钟 | 8 |
| 学习通 / 超星（泛雅） | 上报位置不受真实时间约束，单节分几步报满即可完成，并发开大只增加风控面 | 4 |

学习通这一侧走的是纯协议：`passport2` 登录（账号密码 AES-128-CBC 加密，或手机扫码登录）、`backclazzdata` 拉课程、`gas/clazz` 解析章节、`knowledge/cards` 取任务点、`ananas/status` 拿 `dtoken`、最后用带 `enc` 签名的 `multimedia/log` 上报进度，服务端回 `isPassed` 即完成。不需要浏览器、不需要装脚本。

课程加载说明：章节清单走 App UA 的 `gas/clazz`，只拉有剩余任务点的章节；卡片页 16 线程并发，课程名单先显示、章节节点随后陆续补齐，不再按课程串行等待。

### 学习通加速口径（实测）

- 普通视频（`otherInfo` 为 `ff_d`）：`ananas/status` 拿到 `dtoken` 后等待约 60 秒，再一次性上报满时长，服务端才会返回 `isPassed`；实测 8 路并发一批全部通过，单节时长从 2 分钟到 9 分钟都能在约 65 秒收线。引擎现在按这个节奏批量开表、65 秒后统一收线，不再每 1 秒上报。
- 防快进视频（`otherInfo` 为 `ff_1`）：满时长上报、按 60 秒递进上报、2 倍速递进上报都只返回 `isPassed:false`，进度会停在 100% 但不通过。当前协议无法加速，程序会跳过并在日志里提示，需要官方客户端真实播放（含平台的人脸/防快进校验）。
- 视频上报接口必须带超星 App UA，普通浏览器 UA 会直接 403；该修复已包含在 `report()` 里。

### 学习通扫码登录

没记密码也能用：点账号条上的「扫码登录」，用手机学习通 App 扫程序弹层里的二维码并在手机上确认。确认后自动保存成一个新的学习通账号（不会覆盖已有账号，也不会带上别的账号的密码），会话 Cookie 用 Windows DPAPI 加密写进 `config.json`（字段 `session_enc`）。主页面会自动切到这个新账号并后台读取课程，旧账号保留在顶部胶囊里，点一下即可切回查看。会话失效时重新扫码即可，也可以随时改填密码登录。扫码只对学习通开放，英华没有扫码入口。

### 学习通第二方案：StudyFlow 倍速真实播放（v2.5.0 源码新增）

学习通仍以原来的纯协议上报为**第一方案**，代码、节奏、并发、锁退避都保留。v2.5.0 只给学习通账号加了一层自动兜底，**英华账号/英华 provider 的任何逻辑都不变，也不会进入第二方案**。

- **触发条件（任一）**：任务被标记为防快进 `ff_1`；协议 `report` 返回 `code!=0`；满时长上报始终没有 `isPassed`；`inspect` 提示拿不到 `dtoken` 或状态异常；或第一方案连续失败。普通视频能用协议完成时仍只走协议，不启动浏览器。
- **第二方案做什么**：用 Playwright 驱动系统自带的 Microsoft Edge（独立配置目录 `.profile/studyflow-fallback`），把协议账号的会话 Cookie 注入浏览器，打开该任务所在章节，按顺序选中对应的可见 `<video>`。在页面主世界注入 StudyFlow 0.2.0 的 `guard.js` 守护：高于 2× 时站点脚本读取 `playbackRate/defaultPlaybackRate` 得到 1×，站点自己的回写与 `pause()` 被忽略；插件侧仍以真实 `playbackRate`（默认 8×，可调 1×–8×）推进真实播放和页面原生心跳。到结尾后解除守护并暂停。
- **不伪造完成**：视频真实播完后，程序强制刷新该章节卡片，以学习通服务端返回的 `isPassed` / 已通过状态为准。服务端确认通过才把节点标 `done`（`via=studyflow`）；只是在浏览器里播到 100% 但服务端不确认，节点标 `failed` 并写明原因，不伪造 `isPassed`、不重复轰炸。`ff_1` 若被服务端拒绝，会明确显示失败。
- **范围**：只对学习通的纯视频任务生效；音频 `ff_1`、文档、测验、作业、考试不做第二方案。第二方案需要可用的 Playwright 与 Edge；未安装 Playwright 时只影响兜底功能，原第一方案照常。
- **设置**：桌面端「设置 → 学习通 · 第二方案」可开关 `cx_fallback`（默认开）并调回退倍速 `cx_fallback_rate`（默认 8.0，范围 1.0–8.0）。也可直接写在 `config.json` 的 `global` 里。
- **依赖**：`pip install -r requirements.txt` 已包含 `playwright>=1.50`，复用系统 Edge，不需要 `playwright install` 下载额外浏览器。`tools/build.py` 已增加 `--collect-submodules playwright` 供重新打包。
- **风险提示**：8× 守护只解决前端播放器禁止倍速/回写/暂停；真实心跳仍由页面发出，平台服务端可能按实际时长/心跳/风控判断 `ff_1` 不通过。第二方案是否计入由平台服务端决定，本工具以服务端确认结果为准。
- **离线自测**：
  - `python tools/dev_fallback_test.py`：不联网，用假 provider 验证路由（ff_1 直接兜底、协议被拒/未通过后自动兜底、兜底失败不伪造完成、关闭开关保持原行为、英华绝不进入第二方案）。
  - `python tools/dev_fallback_browser_test.py`：本地 HTTP 假页面 + 6 秒 WAV，真实启动 Edge；页面脚本不停把倍速写回 1× 并 `pause()`，验证守护下仍约 1 秒真实播完、页面始终只读到 1×，以及服务端不确认时返回失败。

### 验证码自动处理（v2.6.0）

- **素材说明**：`ort.min.js` 只是微软 ONNX Runtime Web v1.17.0 通用运行时，不含任何验证码弹窗检测、填表或提交代码；`ort-wasm.wasm` 是它的 WebAssembly 后端。`common.onnx` 是 ddddocr 通用 CRNN OCR 模型（输入 `input1 [1,1,64,W]` 单通道灰度，输出 `output [1,seqlen]` token 下标，8210 类含空字符），`charsets.json` 是字符表。桌面端用原生 `onnxruntime` CPU，不加载浏览器 wasm。
- **本地 OCR**：新增 `app/core/captcha.py`。图片/Canvas 截图 → 透明白底合成 → 灰度 → 动态宽度双线性缩放到高 64 → /255 → ONNX → CTC 去重去 blank → 字符表映射；支持算术题（如 `3+5=?` → `8`）。图片只在内存处理，不上传。
- **学习通第二方案**：`chaoxing_fallback.py` 播放循环每约 2 秒调用 `BrowserCaptchaAssistant.tick(page)`，在所有框架中查找可见且靠近输入框的 `img/canvas` 图形码（按 src/alt/id/class/上下文关键词评分），ElementHandle 截图 → 本地 OCR → 通过原生 `HTMLInputElement.value` setter 填入并派发 `input/change/keyup` → 优先 Enter、再找确认/提交按钮点击；最多尝试 4 次并写日志。支持常见字符/算术图形码。**滑块、点选、旋转、人脸抓拍不在 OCR 能力内，不会硬猜**；这类仍会由第一/第二方案失败/人工处理，避免把验证码点爆。
- **英华 / 协议层**：`Platform` 检测“验证码/滑块/人机验证/captcha”等提示。登录返回带图片的验证码（data URL/base64/bytes）时尝试本地 OCR 并把答案写入 `imgCode`、同步新的 `imgSign` 重试一次；识别失败或不支持则 `AuthFailed` 跳过该账号。已登录后的接口若要求人机验证，抛出 `CaptchaRequired`，引擎把节点标 `captcha_skipped` 并写明“人机验证已跳过”，不再循环请求同一风控接口。
- **模型部署**：Release exe 已内嵌 `common.onnx + charsets.json`（PyInstaller `captcha_assets`）。源码运行把它们放到 `app/core/captcha_assets/`，或 exe 同目录 `models/`，或设环境变量 `STUDYFLOW_CAPTCHA_DIR`。`tools/dev_captcha_test.py` 用合成图验证 OCR、dataURL 与真实 Edge 自动填交。

## 它为什么快

平台的单节学时上限是"该节学习记录创建以来的真实经过时间"，所以单节提不了速，唯一能改的是**同时进行多少节**：每个节点各自计时，一起走就把整门课的墙钟压成最长那一节。

| 做法 | 88 节的课要多久 |
| --- | --- |
| 逐节串行 1:1 | 15.1 小时 |
| 本工具（全节点并行 + 92% 收线） | ≈ 14 分钟墙钟 |

三条平台约束（代码按此实现）：

1. 单节学时上限 = 记录创建以来真实经过时间，报大数值无效。
2. `progress >= 0.92` 时服务端把 `study_total.state` 置为 `"2"`，到点即可收线。
3. 未解锁节点返回 `_code:9`，只能链式推进；对锁自动退避，链上一节完成后立刻唤醒同课锁住的节点。

## 运行

1. 把上面的 exe 放到任意可写目录。
2. 双击启动 → 点「＋ 添加账号」→ 填备注名、学号、密码、学校平台网址 → 保存。
3. 点「开始刷课」。想先看计划不提交学时，点设置里的「只读扫描」。

配置写在 exe 同目录的 `config.json`，日志在 `logs/app.log`，导出报告在 `reports/`。

### 从源码运行

```bash
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv\Scripts\python run.py
```

只开接口、用浏览器调 UI：`python run.py --no-window --port 7331`。

## 界面

- **账号条**在标题栏下方：胶囊是账号标签页（带「学 / 英」平台小标，点一下切换主页面查看的账号），同一行还有 `＋ 添加账号`、「扫码登录」和「管理账号」。
- **大标题**回答唯一的问题：`还需 14 分`。空闲时「准备好了」、结束「全部刷完了」、没账号「还没有账号」（主按钮随之变成「添加账号」）。
- **第二行**纯数字：`6 门课 · 72 节在跑 · 已完成 0/72`。**第三行**：`墙钟 · 学时 · 压缩比`。
- **课程清单**：一门课一行，右侧百分比与剩余时间，底下 6px 进度条。点行才展开每章节的节点方块。
- **日志**常驻右侧一栏，可收起（标题栏右侧「日志」按钮）；按级别过滤，不刷屏。
- 右上角：设置、最小化 / 最大化 / 关闭（关闭 = 收进托盘；托盘菜单有「退出」）。拖标题栏空白移动，双击最大化。

### 账号

- 点击 `＋ 添加账号` 只打开一张全新的空白表单，不会带出已有账号；保存后追加到账号列表并切到这个新账号，不会覆盖旧账号。
- 点击「管理账号」打开已有账号列表：每行显示平台、名称、账号、登录方式和是否参与刷课，可勾选参与、编辑或删除（删除需要再点一次确认）。
- 点击「扫码登录」只用于学习通：手机确认后自动新增/更新该学习通账号、保存会话并切到主页面，不经过添加表单。
- 备注名只是本机显示名，随时可改；为空时显示学号/手机号。编辑时密码留空表示保持原密码不变。
- 密码框默认是一排圆点，**右侧眼睛点一下**才显示明文，再点切回。
- 表单里「测试登录」：真登录一次并报告在学课程数，不提交学时。
- 密码用 **Windows DPAPI**（`CryptProtectData`）加密，只存在这台电脑的 `config.json`；
  换一台电脑/换 Windows 账户解不开，会在卡片上提示重新输入。
- 程序内没有内置账号。别人下载同一个 exe，打开是空列表，各自填各自的。

### 设置

- **同时开几节**（并发）：1–99，默认 8；松手即保存，运行中改也从下一节点起生效。
  8–16 稳，30 以上容易触发限速，99 是上限。
- **工具**：只读扫描（不提交学时）、导出报告（JSON + CSV）。
- **关于**：版本、配置路径、使用说明与「仅供个人学习使用，禁止商用」。
- 收线阈值（92%）与补报间隔（20s）固定在最快档，界面不暴露。

## 配置

`config.json`（放在 exe 同目录，不进版本库）：

```json
{
  "global": { "target": 0.92, "poll": 1.0, "report": 20.0, "concurrency": 8, "autostart": false },
  "accounts": [
    { "name": "我的刷课号", "base_url": "https://jw.example.edu.cn", "school_id": 0,
      "username": "学号", "password_enc": "<DPAPI 密文>", "enabled": true }
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `target` | 收线阈值，0.80–0.999（平台 92% 即完成） |
| `poll` | 调度器心跳，秒 |
| `report` | 单节点补报间隔，秒（20 接近真人节奏） |
| `concurrency` | 同时进行的节点数，1–99，界面可调 |
| `autostart` | 启动即开跑 |
| `enabled` | 是否参与刷课（在账号卡里勾选，可多选） |

每次保存前会把上一版复制成 `config.json.bak`；旧版 `users` + 明文密码会自动迁移成 DPAPI 密文。

## 打包与发布

```bash
python tools/build.py     # -> dist/学习通和英华刷课工具.exe（自己跑的目录，带 config.json）
python tools/release.py   # -> release/学习通和英华刷课工具.exe（发给别人的包，只有 exe）
```

- `dist/`：自己的运行目录，放 `config.json`、`logs/`、`.profile/`；构建只覆盖 exe，不动账号数据。
- `release/`：发布包，脚本先清空再加 exe，永远只有一个文件，没有账号/日志。
- 上传 GitHub：源码进仓库，`release/学习通和英华刷课工具.exe` 传 Releases。`config.json`、`logs/`、`reports/`、`.profile/` 已在 `.gitignore` 中。

## 开发与测试

全部测试都不碰线上账号，用本地假平台（复刻了三条平台约束：学时封顶、92% 判定、`_code:9`）：

```bash
python tools/dev_api_test.py                         # 端到端打一遍本地 API（ALL PASS）
python tools/dev_mock_test.py --spawn --port 17825 --courses 2 --nodes 8 --duration 30 --seconds 75 --report 5
python tools/mock_platform.py --port 17800 --courses 2 --nodes 8 --duration 60   # 可单独起
```

## 目录

```
run.py              入口（源码运行与打包共用）
app/
  main.py           窗口 + 托盘 + 单实例 + 无边框缩放
  server.py         本地 HTTP（127.0.0.1 随机端口）与 JSON API
  core/
    platform.py     登录 / 课程 / 章节 / 节点 / 学时提交
    engine.py       贪心并行调度、节点状态机、暂停与停止
    models.py       账号 / 课程 / 节点与派生统计
    events.py       环形日志缓冲 + 递增 seq
    store.py        路径、配置、DPAPI、单实例互斥
ui/                 index.html / styles.css / app.js（无框架、无构建步骤）
tools/              build.py · release.py · mock_platform.py
                    dev_api_test.py · dev_mock_test.py
docs/               截图
```

## 已知限制

- 英华侧只支持返回上述接口字段的教务平台（`/api/login.json`、`/api/course.json`、`/api/course/chapter.json`、`/api/node/video.json`、`/api/node/study.json`）。
- 学习通侧目前只处理视频/音频任务点；文档、直播回放、章节测验、作业、考试不在自动范围内（照旧手动做）。
- 学习通的章节解析依赖 `studentcourse` 页面的 `id="cur<knowledgeid>"` 结构，平台改版会让它拉不到章节；任务点解析依赖 `knowledge/cards` 的 `attachments` 字段。两处都做了失败跳过，不会崩，但会表现为「0 节」。
- 学习通第一方案上报没有做动态设备指纹签名，也没有过人脸抓拍与滑块验证码：遇到 403 或无 dtoken 会按未解锁退避/失败，重试用尽后若第二方案开启则转真实播放兜底。第二方案依赖页面 DOM 与 StudyFlow 守护，遇到人脸抓拍/身份确认/服务端不认 `ff_1` 仍会失败，需要本人处理。
- v2.6.0 已重新打包并发布 Release exe（内嵌 OCR 模型）；仓库 v2.0.0/v2.4.0 是旧构建。
- 学习通扫码登录的会话 Cookie 存在本机 `config.json`（DPAPI 加密），换电脑或换 Windows 账户解不开，需要重新扫码。二维码由学习通官方登录页生成，有效期约 3 分钟。
- 同一账号不要同时在两处刷（登录互踢）；程序用互斥体挡了双开。
- 学时曲线不自然：一门课在几十分钟里报出几百分钟学时，平台若做在线时长比对能看出来——这是方法本身的风险，不是实现的 bug。
- Windows 专用：DPAPI 与托盘/窗口控制都走 Win32 API。

## 许可

仅供个人学习使用，禁止商用。详见 [LICENSE](LICENSE)。
