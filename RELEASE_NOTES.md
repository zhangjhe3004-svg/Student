# Student v1.0.0

首个公开修补版 Release。

## 本版本内容

- 基于原项目 [yatori-dev/yatori-go-console](https://github.com/yatori-dev/yatori-go-console) 修补。
- 修复英华课堂 `studyId` 节点切换卡住问题。
- 修复配置生成器“账户类型”无法选择其他平台的问题。
- 学习通新增 `cxNode` 并发与 `fast` 快速提交（提交值封顶，不制造脏数据）。
- 新增脏数据自动修复程序：对历史秒刷遗留的“满进度未通过”视频，用浏览器完整播放回写服务端状态。
- 批处理启动后显示本仓库与原作者地址。

## 下载

下载附件 `Student.zip`，解压后：

1. 将 `config.example.yaml` 复制为 `config.yaml`；
2. 用浏览器打开 `配置文件生成器.html` 填写账号并导出配置；
3. 双击 `main.bat`（学习通/多平台）或 `start.bat`（英华课堂）启动。

> 请勿把含账号密码的 `config.yaml` 上传到公开仓库。

## 欢迎 PR

欢迎各位提交 Issue 和 Pull Request！无论是修 bug、补平台、优化说明、加测试用例，都欢迎直接开 PR。提交前请确认不包含账号密码、大文件和运行日志。

免责声明：本项目仅供技术学习交流，严禁商业化、代刷或任何违反学校规定的用途。
