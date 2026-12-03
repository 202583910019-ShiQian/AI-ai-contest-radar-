# AI 竞赛雷达 ai-contest-radar

定时收集 Kaggle、天池、DataFountain（CCF BDCI）、讯飞等国内外 AI 赛事，按你的关注方向打分，把新赛事、截止提醒和每日/每周摘要推送到企业微信群。点消息里的「感兴趣 / 忽略」后，后续推荐会随之调整。

## 功能

- **8 个数据源**：Kaggle、天池、DataFountain（含 CCF BDCI）、讯飞开放平台、Zindi、EvalAI、DrivenData、CodaLab。
- **信息抽取**：报名截止、比赛截止、奖金（统一折算人民币比较）、数据规模、是否需要 GPU、难度，每条附原始链接。
- **跨平台去重**：同一比赛在多个平台发布时只推一次。
- **分类**：关键词规则兜底，可选用 DeepSeek 等 OpenAI 兼容接口对新赛事做分类和一句话摘要。每次运行有数量上限，内容不变不重复调用。
- **打分（0-100）**：匹配度、含金量、剩余时间、参与难度、硬件要求，权重在 `config.yaml` 中可调。
- **推送**：
  - 新赛事：达到分数线且匹配关注方向时立即推送。
  - 截止提醒：截止前 72 小时和 24 小时各提醒一次（标记感兴趣或高分的赛事）。
  - 摘要：每天一次，周一为周报。首次运行只发一条摘要，避免刷屏。
- **反馈学习**：根据「感兴趣/忽略/已报名」的历史，调整同类方向、平台、主办方的权重。被忽略的赛事不再推送。

## 不支持的平台

| 平台 | 原因 |
|---|---|
| Codabench | 返回反爬页面，无法稳定抓取 |
| 和鲸 Heywhale | 接口需要验证码 |
| Datawhale | 赛事页是前端渲染，没有公开接口；其赛事大多挂在天池、讯飞等平台，已间接覆盖 |
| AI Challenger | 2019 年后停办 |

## 快速开始（本地）

```bash
git clone https://github.com/202583910019-ShiQian/AI-ai-contest-radar-.git ai-contest-radar
cd ai-contest-radar
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python -m contest_radar sources          # 检查各数据源是否可访问
python -m contest_radar run --dry-run    # 完整跑一遍，只打印消息，不推送也不写数据库
```

需要的环境变量见 [.env.example](.env.example)。都可以不填：没有 Kaggle 凭据就跳过 Kaggle，没有大模型 key 就只用关键词分类，没有配置任何推送渠道就不推送。

### 推送渠道（至少配一个，可同时启用）

**邮件（QQ 邮箱，免费）**：QQ 邮箱网页版 → 设置 → 账号与安全 → 安全设置 → 开启「POP3/IMAP/SMTP 服务」，按提示验证后得到 16 位授权码。

- `RADAR_SMTP_USER`：发件邮箱，如 `123456@qq.com`
- `RADAR_SMTP_PASSWORD`：上面的授权码（不是 QQ 密码）
- `RADAR_MAIL_TO`：收件人，多个用逗号分隔；留空则发给自己

其他邮箱改 `config.yaml` 里的 `email.smtp_host` 即可（如 163 邮箱用 `smtp.163.com`）。

**企业微信群机器人**：群聊 → 右上角 → 添加群机器人 → 复制 webhook 地址，`key=` 后面那段就是 `WECOM_WEBHOOK_KEY`（填完整 URL 也可以）。

## 部署方式一：GitHub Actions（推荐，免服务器）

1. Fork 本仓库。
2. Settings → Secrets and variables → Actions，添加：
   - 推送渠道（至少一组）：`RADAR_SMTP_USER` + `RADAR_SMTP_PASSWORD`（+ 可选 `RADAR_MAIL_TO`），或 `WECOM_WEBHOOK_KEY`
   - `DEEPSEEK_API_KEY`（可选）
   - `KAGGLE_USERNAME`、`KAGGLE_KEY`（可选，在 Kaggle 设置页 Create New Token 获取）
3. Actions 页面启用 workflow，手动运行一次 `radar`。

工作方式：

- 每 30 分钟运行一次（GitHub 的定时任务可能延迟几分钟到十几分钟）。
- SQLite 数据库保存在 `state` 分支，每次覆盖为单个提交，不会让仓库变大。
- 反馈：消息中的链接会打开一个预填好的 Issue，点「Submit」即可。Issue 创建后会立即触发一次运行，记录反馈并自动关闭该 Issue。只接受仓库所有者、成员和协作者提交的反馈，其他人可在 `feedback.allowed_users` 中添加。
- 注意：仓库 60 天没有新提交时，GitHub 会自动停用定时任务，届时到 Actions 页面重新启用即可。

## 部署方式二：Docker 自托管

适合有服务器、希望点击链接直接记录反馈的情况。

```bash
cp .env.example .env    # 填写 key，并设置 RADAR_PUBLIC_URL 和 RADAR_FEEDBACK_SECRET（随机长字符串）
docker compose up -d --build
docker compose logs -f
```

- 容器内每 30 分钟抓取一次，同时在 8080 端口提供反馈链接服务（`/fb`）和健康检查（`/healthz`）。
- 反馈链接带 HMAC 签名，无法伪造。`RADAR_PUBLIC_URL` 必须是手机能访问到的地址。
- 数据库在 `./data/radar.db`，`config.yaml` 以只读方式挂载，修改后重启容器生效。

## 配置

所有可调项都在 [config.yaml](config.yaml)：

- `interests`：关注方向及权重。
- `categories`：每个方向的关键词，可自行增加方向。
- `exclude_keywords`：直接排除的关键词。
- `include_practice`：是否推送常年开放的练习赛、学习赛。
- `hardware.gpu_vram_gb`：你的显存大小，用于硬件要求打分。
- `weights`：五项评分的权重。
- `notify`：推送分数线、提醒时间、摘要时间等。
- `llm`：接口地址、模型名、每次调用上限。
- `feedback.mode`：`github` / `web` / `none`。

## 命令

```bash
python -m contest_radar run [--dry-run] [--no-llm] [--digest] [--source tianchi]
python -m contest_radar sources               # 检查数据源
python -m contest_radar list -n 20            # 按得分列出进行中的赛事
python -m contest_radar feedback like tianchi:532536   # like / ignore / joined
python -m contest_radar serve                 # 常驻模式（Docker 默认命令）
```

## 开发

```bash
pip install pytest
python -m pytest -q
```

`tests/fixtures` 中是从各平台裁剪的真实响应样本。平台改版导致解析失败时，健康信息会出现在摘要底部（连续失败 6 次以上的数据源会单独提示）。

## 许可证

MIT
