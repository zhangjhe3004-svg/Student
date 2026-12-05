# Student - Yatori 课程助手修补版

> 本项目基于 [**yatori-dev/yatori-go-console**](https://github.com/yatori-dev/yatori-go-console) 修补而来，保留原项目的使用方式与配置格式，并针对实际使用中遇到的若干问题做了修复与增强。
>
> 原作者仓库：<https://github.com/yatori-dev/yatori-go-console>  
> 本仓库：<https://github.com/zhangjhe3004-svg/Student>

## 📢 作者有话说

> 1、本项目不是官方分支，只是个人在使用原项目过程中做的问题修补，功能和配置尽量与原版保持一致。
> 2、原项目作者学业繁忙，更新较慢；本仓库仅收录本人实际验证过的修补，不保证覆盖所有平台/场景。
> 3、请只用于**本人课程的学习辅助与技术研究**，不要用于商业化、代刷或任何违反学校规定的用途。

## 🎯 功能/特性

| 功能/特性 | 状态 |
| --- | --- |
| 独立程序，不依赖浏览器（常规刷课） | ✅ |
| 英华课堂 studyId 修复（节点切换不再卡住） | ✅ |
| 配置生成器（修复平台下拉框无法选择的问题） | ✅ |
| 学习通 `cxNode` 多任务点并发 | ✅ |
| 学习通 `fast` 快速提交（提交值封顶，避免制造脏数据） | ✅ |
| 脏数据自动修复（浏览器完整播放回写服务端状态） | ✅ |
| 满进度未通过视频自动识别、入队、跳过 | ✅ |
| 实时进度条（不刷屏） | ✅ |
| 固定 1.5s 卡片节流（避免 HTTP 202 限流） | ✅ |
| 多账号同刷 / 灵活配置文件 | ✅ |
| 邮箱通知 / AI 自动答题 / 外置题库 | ✅ |
| 手机号 + 短信验证码登录（无需保存密码） | ✅ |
| 按课程链接只刷指定课程/章节 | ✅ |
| 登录后用数字序号选择课程（`1` / `1,3` / `2-4` / `all`） | ✅ |
| Docker 部署 | ❌（本修补版暂未提供） |
| 未完整实现的平台自动回退原作者 `main.exe` | ✅ |
| 原作者全平台源码随仓库附带（`third_party/`） | ✅ |

## 🎯 支持平台

配置生成器可选：英华课堂、学习通、学习公社(ENAAE)、随行课堂(Welearn)、智慧职教、重庆工学院 CQIE、码上研训、仓辉、青书学堂、海旗科技、TTCDW、微班、中国继续教育、中国大学 MOOC、智慧树、工学云。

> 各平台实际支持程度以原项目说明为准；本修补版主要验证的是 **学习通(XUEXITONG)** 与 **英华课堂(YINGHUA)**。

## 🎉 食用方式

### 可执行文件

1. 到本仓库 [Releases](https://github.com/zhangjhe3004-svg/Student/releases) 下载 `Student.zip` 并解压；如需给未完整实现的平台使用 `main.exe` 兜底，再单独下载 `main.exe` 并放到解压目录根目录。
2. 把 `config.example.yaml` 复制为 `config.yaml`，用浏览器打开 `配置文件生成器.html` 填写账号并导出配置。
3. 双击 `main.bat` 启动**学习通及多平台**刷课；双击 `start.bat` 启动**英华课堂**修补版。
4. 不想在 `config.yaml` 保存密码时，双击 `手机验证码登录刷课.bat`：先输入**手机号**，再选择模式 `1`（课程链接）或 `2`（登录后数字选课）。短信验证码会在同一个窗口里提示输入。
5. 两个常规批处理启动后都会显示本仓库地址与原作者地址。

> 注意：`config.yaml` 含账号密码，**不要上传到任何公开仓库**。本仓库 `.gitignore` 已默认排除它。手机号验证码登录不会把密码写入配置。`Student.zip` 是脱敏源码包，不含 `config.yaml` 和 `main.exe`；`main.exe` 以独立附件提供。

### 源码运行

```bash
pip install requests pyyaml playwright
python -X utf8 scripts/超星刷课脚本.py --config config.yaml
```

如需使用“脏数据自动修复”，请保持系统已安装 Microsoft Edge 或 Chrome；修复程序会无窗口打开章节页并完整播放视频，耗时等于视频真实时长之和。

```bash
python -X utf8 scripts/repair_dirty.py --dry-run
python -X utf8 scripts/repair_dirty.py --scan --course 计算机组成原理
```

### 手机号验证码登录 + 指定课程链接

```bash
python -X utf8 scripts/手机号验证码登录刷课.py \
  --phone 你的手机号 \
  --course-link "https://mooc1.chaoxing.com/mycourse/studentstudy?courseId=...&clazzid=...&cpi=..."
```

流程：脚本先直接调用超星短信接口发送验证码；若触发点选/滑块验证，会自动打开可见 Edge，点击“获取验证码”后由你在浏览器里完成验证，再回到控制台输入 6 位短信码。登录成功后只刷链接里对应的课程；链接中出现 `chapterId` / `knowledgeid` 时，只处理对应章节。可用 `--list` 先只读检查任务点，`--fast` / `--cxnode N` 覆盖配置里的快速提交与并发设置。

### 手机号验证码登录 + 登录后数字选课

```bash
python -X utf8 scripts/手机号验证码登录刷课.py --phone 你的手机号 --select-course
```

登录成功后脚本会列出全部课程，按窗口提示输入序号即可，例如 `1`、`1,3,5`、`2-4`、`all`。只刷选中的课程，不会碰其他课程。同样支持 `--list` / `--fast` / `--cxnode N` 等参数。

## 🔧 本修补版相对原项目的改动

- 修复英华课堂切换节点时 `studyId` 未重置导致进度卡住的问题。
- 修复配置生成器中静态提升索引冲突导致“账户类型”下拉框无法选择平台的问题。
- 学习通新增 `cxNode` 并发与 `fast` 快速提交，并将提交值严格封顶在 `duration-1`，避免把进度推成“满进度未通过”的脏数据。
- 检测节点改为原地实时进度条；卡片节流固定 1.5s，避免 HTTP 202 限流。
- 新增 `repair_dirty.py`：对历史秒刷遗留的脏数据视频，用浏览器完整真实播放的方式回写服务端状态。
- 启动批处理加入本仓库与原作者仓库地址。
- 新增手机号 + 短信验证码登录入口：协议优先、浏览器辅助兜底，登录态直接交给现有学习通刷课逻辑，不保存密码。
- 新增按课程链接定位课程/章节，以及登录后数字选课两种模式，可用 `手机验证码登录刷课.bat` 只刷指定课程。
- 把原作者 `yatori-go-core` 全平台 Go 源码复制到 `third_party/`，供对照与二次开发；对 Python 端尚未完整实现的平台（微班、中国继续教育、智慧树、工学云、仓辉、中国大学MOOC 等），`runner.py` 自动改用原作者 `main.exe` 执行，保证每个平台都有可运行路径。用 `python scripts/platforms/runner.py --no-exe` 可关闭回退。

## 🤝 贡献

欢迎各位提交 Issue 和 PR！如果你修好了某个平台的问题、补充了说明、或增加了测试用例，都欢迎直接开 PR。提交前请确认：

- 不要提交 `config.yaml`、`config_yinghua.yaml` 等含账号密码的文件；
- 不要提交 `*.exe`、`*.zip` 等大文件；
- 修改脚本后至少做一次语法校验。

## 🧾 免责声明

> 代码已开源，程序只供技术学习使用；严禁贩卖、严禁滥用。若对贵公司造成损失立马删库（保命 doge）。
> 他人或组织使用本代码进行的任何违法行为与本仓库作者无关，代码仅作技术学习交流。
> 本项目基于原作者项目修补，原项目版权与声明归原作者所有。

## 🔗 相关链接

- 原作者仓库：<https://github.com/yatori-dev/yatori-go-console>
- 原作者核心库：<https://github.com/yatori-dev/yatori-go-core>
- 原作者文档：<https://yatori-dev.github.io/yatori-docs/yatori-go-console/docs.html>
- 原版配置生成器：<https://yatori-dev.github.io/yatori-config-generate/>
