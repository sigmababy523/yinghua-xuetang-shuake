# 英华学堂刷课工具

可视化网课学时加速工具（Windows 桌面端，pywebview + 原生 HTML/CSS/JS）。

设计目标：**打开就能用，点一下开始，一眼知道还要多久。** 所有可调参数只留一个「同时开几节」，其余固定为实测最快值。

## 下载

**[⬇ 下载 英华学堂刷课工具（最新版 exe）](https://github.com/sigmababy523/yinghua-xuetang-shuake/releases/latest)**

发布资产文件名 `yinghua-xuetang-shuake-v2.0.0.exe`。单文件 exe，无需安装 Python；下载后放到任意可写目录双击运行。账号和密码只保存在你的电脑上（Windows DPAPI 加密），第一次运行是空账号列表，自己填自己的。

![界面](docs/screenshot.png)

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

- **账号条**在标题栏下方：胶囊是参刷账号（点一下切换这次刷不刷），`＋ 添加账号` 就在同一行。
- **大标题**回答唯一的问题：`还需 14 分`。空闲时「准备好了」、结束「全部刷完了」、没账号「还没有账号」（主按钮随之变成「添加账号」）。
- **第二行**纯数字：`6 门课 · 72 节在跑 · 已完成 0/72`。**第三行**：`墙钟 · 学时 · 压缩比`。
- **课程清单**：一门课一行，右侧百分比与剩余时间，底下 6px 进度条。点行才展开每章节的节点方块。
- **日志**常驻右侧一栏，可收起（标题栏右侧「日志」按钮）；按级别过滤，不刷屏。
- 右上角：设置、最小化 / 最大化 / 关闭（关闭 = 收进托盘；托盘菜单有「退出」）。拖标题栏空白移动，双击最大化。

### 账号

- 备注名只是本机显示名，随时可改；为空时显示学号。
- 密码框默认是一排圆点，**右侧眼睛点一下**才显示明文，再点切回。
- 每张卡「测试登录」：真登录一次并报告在学课程数，不提交学时。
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
| `enabled` | 是否参刷（在账号条点一下切换） |

每次保存前会把上一版复制成 `config.json.bak`；旧版 `users` + 明文密码会自动迁移成 DPAPI 密文。

## 打包与发布

```bash
python tools/build.py     # -> dist/英华学堂刷课工具.exe（自己跑的目录，带 config.json）
python tools/release.py   # -> release/英华学堂刷课工具.exe（发给别人的包，只有 exe）
```

- `dist/`：自己的运行目录，放 `config.json`、`logs/`、`.profile/`；构建只覆盖 exe，不动账号数据。
- `release/`：发布包，脚本先清空再加 exe，永远只有一个文件，没有账号/日志。
- 上传 GitHub：源码进仓库，`release/英华学堂刷课工具.exe` 传 Releases。`config.json`、`logs/`、`reports/`、`.profile/` 已在 `.gitignore` 中。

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

- 只支持返回上述接口字段的教务平台（`/api/login.json`、`/api/course.json`、`/api/course/chapter.json`、`/api/node/video.json`、`/api/node/study.json`）。
- 同一账号不要同时在两处刷（登录互踢）；程序用互斥体挡了双开。
- 学时曲线不自然：一门课在几十分钟里报出几百分钟学时，平台若做在线时长比对能看出来——这是方法本身的风险，不是实现的 bug。
- Windows 专用：DPAPI 与托盘/窗口控制都走 Win32 API。

## 许可

仅供个人学习使用，禁止商用。详见 [LICENSE](LICENSE)。
