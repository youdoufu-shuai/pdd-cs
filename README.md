<div align="center">

# PDD·CS　拼多多智能客服

**把多家店铺的咨询排进一个队列，先处理没回上的那几条。**

规则接待　·　可选 AI　·　人工接管　·　会话质检

<kbd>v2.3.0</kbd>　<kbd>Python 3.10+</kbd>　<kbd>Windows · macOS · Linux</kbd>　<a href="LICENSE">AGPL-3.0</a>

[本地演示](#本地演示)　｜　[接入店铺](#接入店铺)　｜　[接待流程](#接待流程)　｜　[部署与备份](#部署与备份)　｜　[从旧版升级](docs/upgrade-2.3.md)

</div>

[![接待工作台，按紧急程度查看两家模拟店铺的待处理会话、接待趋势和连接状态](docs/dashboard.png)](docs/dashboard.png)

<p align="center"><sub>两家虚拟店铺的实机演示。点击截图查看大图。</sub></p>

## 本地演示

准备好 Python 3.10 或更高版本。[下载源码 ZIP](https://github.com/youdoufu-shuai/pdd-cs/archive/refs/heads/main.zip) 并解压，或用 Git 获取项目。

```bash
git clone https://github.com/youdoufu-shuai/pdd-cs.git
cd pdd-cs
```

在项目目录打开终端，按系统执行一条命令。首次运行会创建虚拟环境并安装依赖。

| 系统 | 启动两家模拟店铺 |
| --- | --- |
| Windows PowerShell | `.\start.bat --demo` |
| macOS / Linux | `bash start.sh --demo` |

打开 [本地演示面板](http://127.0.0.1:38619/)。**无需店铺账号，无需 API Key。** 演示使用临时数据库，不读取正式店铺登录态。用 `Ctrl+C` 退出并清理模拟数据。

**试着处理一笔退货。** 在工作台按 `/`，搜索订单号 `DEMO-2876`，打开「南风」的会话。查看转接失败前的对话，点「人工接管」，再试试「标为已处理」。切到「决策测试台」，对比「发货时间」和「退货售后」会走哪条规则。

<details>
<summary>手动安装、指定端口或在无桌面环境运行</summary>

在独立虚拟环境中执行以下命令。安装后也可以直接使用 `pdd-cs demo`。

```bash
python -m pip install .
python -m pdd_cs demo --port 38619 --seconds 180 --no-browser
```

`demo` 命令默认运行 180 秒。`--seconds 0` 表示持续运行，`--port 0` 会选择空闲端口并在终端显示地址。启动脚本的 `--demo` 模式默认持续运行。

</details>

## 接入店铺

> [!IMPORTANT]
> 正式服务连上店铺后就可能自动回复。请先核对示例话术、营业时间和转人工安排。已有部署请先看 [2.3 升级与回滚](docs/upgrade-2.3.md)。

Windows 双击 `start.bat`，macOS / Linux 运行 `bash start.sh`。首次启动会生成 `config/config.yaml`，面板默认在 [127.0.0.1:38617](http://127.0.0.1:38617/)。

| 步骤 | 在工作台里做什么 |
| --- | --- |
| **01　准备话术** | 在「话术与知识库」录入实际商品信息和售后规则。在「系统设置」核对默认回复、营业时间和告警。 |
| **02　模拟咨询** | 在「决策测试台」用虚构问题检查命中规则、首轮身份说明和转接原因。测试不会给买家发消息。 |
| **03　连接店铺** | 在「店铺与登录」逐店登录有客服权限的账号，确认店铺显示「在线接待」。首次接入建议有人值守。 |

**AI 可以按需启用。** 不填密钥也能用关键词、商品话术、转人工和默认回复。启用 AI 时，在「系统设置」填写兼容 OpenAI Chat Completions 的服务地址和模型。凭据可用 `PDD_CS_LLM_KEY` 提供，当前使用静态 Bearer 认证，不会自动刷新 OAuth 凭据。

每家店铺独立保存登录态和会话。话术、知识库等配置默认共享，切换右上角店铺只改变查看范围。业务差异较大的店铺可分别部署，避免混用承诺和商品信息。

[首次使用指南](docs/beginner.md)　·　[决策测试台预览](docs/decision-test-optimized.png)　·　[配置示例](config/config.example.yaml)

## 接待流程

<p align="center">
  <a href="docs/desk-mobile.png"><img src="docs/desk-mobile.png" width="31%" alt="手机上的接待队列"></a>
  <a href="docs/conversation.png"><img src="docs/conversation.png" width="31%" alt="会话详情和人工接管操作"></a>
  <a href="docs/insights-mobile.png"><img src="docs/insights-mobile.png" width="31%" alt="移动端运营洞察和会话质检"></a>
</p>

| 你想做什么 | 操作与结果 |
| --- | --- |
| 管理话术 | 按编号、关键词、回复或备注检索，区分包含、精确和正则匹配。编辑时保留优先级和附加字段，保存关键词无需店铺重连。 |
| 找到最需要跟进的买家 | 从「待处理」筛选异常、超时、待回复或人工会话。到「全部会话」搜索昵称、UID、消息或订单号。 |
| 接手一段对话 | 点「人工接管」暂停这位买家的自动回复，在商家后台沟通。点「恢复自动回复」后，从下一条进线开始重新判断。 |
| 核实发送结果 | 回执不明确时先去商家后台查证。系统保留待核实记录，不会盲目补发。处理完再点「标为已处理」，这一步不会给买家发消息，也不会解除接管。 |
| 调整排班和话术 | 「运营洞察」展示近 24 小时的进线分布、转接原因、质检结果与知识缺口。点击质检记录可打开对应店铺的原会话。 |
| 导出周报 | 在工作台选择近 7、14 或 30 天，导出每日汇总 CSV。文件不含聊天正文，日期按北京时间划分，包含今天。 |

今日统计来自本机数据库，待处理会话可跨日保留。平均首响按本次运行中已回复的会话计算。质检结果供人工复核，不能替代平台判定。

[查看话术编辑器](docs/admin-content.png)　·　[查看运营洞察](docs/insights.png)　·　[值班与故障排查](docs/operations.md)　·　[售后处理指南](docs/after-sales.md)

## 部署与备份

服务器可按 [Docker / systemd 部署指南](docs/deployment.md) 运行。建议保留回环监听，通过 SSH 隧道访问面板。

```bash
ssh -N -L 38617:127.0.0.1:38617 user@example.com
```

将 `user@example.com` 换成自己的服务器登录地址，随后在本机打开 [正式面板](http://127.0.0.1:38617/)。启用面板令牌后，请在登录表单输入，避免把令牌放进网址。

| 检查或维护 | 用途 |
| --- | --- |
| `python -m pdd_cs doctor --offline` | 检查依赖、配置、规则、端口和本地登录文件，不向平台验证登录态 |
| `python -m pdd_cs backup` | 在线备份会话库到数据目录的 `backups/`，完成完整性检查后写出，不覆盖同名文件 |
| `GET /healthz` | 检查进程是否响应 |
| `GET /healthz?strict=1` | 至少有一家店铺、所有启用店铺都已连接且无启动错误时返回 200，否则返回 503 |

**备份还需单独保留配置和部署环境变量。** 数据库、日志、导出的会话、Cookie 和密钥都应限制访问。启用外部 AI、语音识别、告警或监控后，相关内容可能发送给所配置的服务。使用旧版登录态同步扩展的用户，请先停用旧扩展，再参考 [浏览器扩展说明](browser-extension/README.md)。

本项目由社区独立维护，仅供有权限的自有店铺使用。平台接口和规则可能变化，请根据商家后台的实际要求决定是否接入，并安排人工处理异常。

## 开发验证

<details>
<summary>运行测试、离线自检和浏览器验收</summary>

在独立虚拟环境中执行。测试店铺的登录文件和会话库保存在临时目录中。扩展测试另需 Node.js，公开检查需要 Git 工作区。

```bash
python -m pip install -e ".[dev]"
python -m pytest
python scripts/verify_all.py
node --test tests/test_browser_extension_privacy.cjs
python scripts/package-browser-extension.py --check
python scripts/check-publication.py
```

可选的浏览器验收会启动模拟店铺，检查登录、切店、分页、订单搜索、人工接管、趋势导出和首次使用流程。

```bash
python -m pip install playwright
python -m playwright install chromium
python scripts/smoke_dashboard.py
```

使用本机 Chrome 可加 `--channel chrome`。安装 WebKit 后可加 `--engine webkit`。提交前运行 `python scripts/check-publication.py --staged` 并人工检查截图与提交信息。

</details>

[系统架构](docs/architecture.md)　·　[规则与实现对照](docs/compliance-matrix.md)　·　[来源与致谢](NOTICE)　·　[开源许可](LICENSE)
