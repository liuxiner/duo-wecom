# WeCom Bot Timer Test

This folder is a minimal smoke test for Enterprise WeChat / WeCom group message push, formerly called group robot.

Official doc checked: https://developer.work.weixin.qq.com/document/path/91770

## 1. Bot / Webhook 申请

1. 在企业微信群里打开群设置。
2. 找到 `消息推送`，旧客户端可能显示为 `群机器人`。
3. 创建一个消息推送，填写名称。
4. 创建完成后复制 webhook URL，格式类似：

```text
https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
```

保护好 webhook。拿到 URL 的人可以直接向群里发消息，不要提交到 GitHub、博客、截图或公开日志。

## 2. 本地 dry-run 验证

进入测试目录并让 `uv` 准备 Python 环境：

```bash
cd wecom-test
uv sync
```

需要真实发送时，先准备本地环境变量文件：

```bash
cp .env.example .env
# 然后编辑 .env，把 REPLACE_WITH_YOUR_KEY 换成真实 webhook key
```

不发真实消息，只看 payload：

```bash
uv run python wecom_bot_timer.py --once --dry-run --message "WeCom 通路 dry-run"
```

## 3. 真实发送一次

```bash
uv run --env-file .env python wecom_bot_timer.py --once --message "WeCom webhook 通路测试"
```

成功时企业微信接口会返回 `{"errcode":0,"errmsg":"ok"}`，同时群里能看到消息。

## 4. 工作时间每 30 分钟发送

脚本内置循环方式，默认 `Asia/Shanghai`、周一到周五、`09:00-18:00`、每 30 分钟：

```bash
uv run --env-file .env python wecom_bot_timer.py --loop --message "Worktime heartbeat"
```

自定义工作时间：

```bash
uv run --env-file .env python wecom_bot_timer.py \
  --loop \
  --interval-minutes 30 \
  --weekdays 1-5 \
  --work-start 09:30 \
  --work-end 18:30 \
  --message "Worktime heartbeat"
```

只做一次循环验证，不无限跑：

```bash
uv run python wecom_bot_timer.py \
  --loop \
  --dry-run \
  --max-sends 1 \
  --work-start 00:00 \
  --work-end 23:59
```

## 5. Cron 方式

如果不想让 Python 脚本常驻，可以参考 `crontab.example`。它用系统 cron 每 30 分钟通过 `uv run` 调用一次 `--once`。
