# Alpaca 纸面交易台

美股交易使用 Alpaca Paper。账号、口令和 TOTP 验证成功后进入交易台。八个页面涵盖账户、持仓、行情、限价单预览与确认、撤单、历史、成交、账户快照和审计。每 15 秒刷新，页面时间同时显示 UTC 和北京时间。

## 本地验证

需要 Python 3.13。程序仅使用 Python 标准库。下面的测试使用假的 Alpaca 响应。

```sh
python -m unittest discover -s tests -t .
node --check papertool/static/app.js
```

复制 .env.example 为 .env，使用自己的 Alpaca Paper API 凭证，设置 PAGE_USERNAME、至少 12 个字符的 PAGE_PASSWORD，以及至少 160 位随机 TOTP_SECRET（Base32）。ALPACA_BASE_URL 与 ALPACA_DATA_URL 留空时使用任务书地址。BIND 默认为 127.0.0.1，PORT 默认为 8080。SYMBOLS 默认为 AAPL,MSFT,SPY。账号口令和种子通过本机或服务器的环境文件填写。

初始化 MFA 时，在密码管理器生成一个随机的 20 字节 Base32 种子，或在可信机器上运行 `python -c 'import base64,secrets; print(base64.b32encode(secrets.token_bytes(20)).decode())'`。在验证器中手动添加「基于时间」的密钥，使用同一个种子。参数为 6 位、30 秒、SHA-1。登入时同时输入账号、口令和当前验证码。验证器应与服务器时间同步。

本机调试使用 `python -m papertool`。打开 http://127.0.0.1:8080。容器版使用 Linux Docker 主机网络，使容器中的回环地址就是服务器的回环地址。容器使用 UID/GID 10001，并持久化 /app/data。

## 两条策略

任务书的美股入口采用 AAPL、MSFT、SPY 白名单、day 限价单、1 股与 1,000 美元上限、一次性人工确认。BTC/ETH 策略使用独立 SQLite 模拟账本，只读取 Alpaca 的加密行情。

- 每 15 秒检查 BTC 本小时开盘价、本小时分钟线最高价和最新成交价。回撤严格大于 0.25% 时模拟买入 1,000 美元。涨幅严格大于 1% 时模拟卖出 BTC 仓位的一半。
- 每笔模拟 BTC 成交配一笔等美元名义金额的反向 ETH 成交。两腿同时记账。初始账本为 50,000 美元、0 BTC、5 ETH，便于模拟卖出 ETH。余额或 ETH 持仓不足时跳过该组合。
- 买和卖各每 UTC 小时最多执行一次。同一采样同时满足时先处理卖出。使用最新成交价模拟成交，无法捕获两次轮询之间的所有触发。缺整点行情或行情过期时记录错误。总览显示最近采样和模拟成交。
- 账户快照、订单审计、自选、登录会话摘要、验证码防重放状态、预览、策略成交与仓位存入 data/papertool.db。券商订单与成交按需查询。历史委托单次查询最多返回 500 条，可缩小日期范围。

### Alpaca Paper 策略执行

`CRYPTO_STRATEGY_MODE` 默认为 `simulation`。批准扩展交易范围及自动提交后，在服务器环境文件设置 `CRYPTO_STRATEGY_MODE=alpaca_paper` 并按新标签发布。策略采用 IOC 限价单。BTC 买入的委托金额上限为 1,000 美元，卖出数量取 BTC 可卖数量的一半，均按 Alpaca 资产精度向下取整。

策略 B 只处理本策略提交的 BTC 订单。BTC 的 IOC 委托终结后，根据 Alpaca 报告的累计实际成交金额发一次 ETH 反向委托。ETH 可卖持仓不足会阻止相应交易。未对冲余额和拒单原因显示在总览。ETH 委托终结后如有剩余差额，保留记录供核对，由操作员决定如何处理。

SQLite 的 `strategy_order` 保存委托意图、客户委托编号、Alpaca 订单号和成交进度。遇到提交结果不明时，后台按原编号持续查询，对账完成前暂停新委托，避免重复下单。切回 `simulation` 后，策略停止向券商发单；切换前应在 Alpaca 核对待处理订单和未对冲金额。

## GitHub 与发布

创建名为 papertool 的私有空仓库，关联 origin。首次推送 main 后启用删除限制、PR 必须经 1 人审批以及禁止强推。后续改动从最新 main 开功能分支，提交到 GitHub，按 templates/pr_body.md 填写 PR。由同学审阅并处理至少两条意见，再通过网页合并。验收发布使用合并后的注释标签 v0.1.0。需要演练回滚时，先准备一份已验收并具备容器配置的上一版本。发布前核查 Git 历史中的 APCA 和 PAGE_PASSWORD 相关改动。GitHub 记录提交、PR 和标签，练习机单独记部署结果。

## 服务器变更与验收

1. 使用装有 Docker Engine、Docker Compose v2 和 Git 的独立 Linux 练习机。将只读 Deploy Key 公钥添加到私有库。此部署示例由管理员维护发布目录与文件，容器进程使用非 root 用户。
2. 在练习机上克隆到 /opt/papertool，使用受信任的仓库 SSH 主机指纹。检出经批准的发布标签。创建持久化目录 `sudo install -d -m 750 -o 10001 -g 10001 /opt/papertool/data`。
3. 创建权限为 600 的 /etc/papertool.env 并填写配置。安装 deploy/papertool.service 至 /etc/systemd/system，执行 `sudo systemctl daemon-reload`。应用只监听 127.0.0.1。
4. 提交 deploy/change-request.md 内容至变更系统并获得批准。在练习机运行 `sudo bash /opt/papertool/deploy/release.sh v0.1.0 <变更编号>`。成功后执行 `sudo systemctl enable papertool`。脚本拉取注释标签、构建镜像、启动并等待健康检查。服务器的 data/releases.tsv 会记录 UTC 时间、变更号、目标标签、提交 SHA、结果和上个标签。回滚时同一脚本指定上一个已验证标签并保留数据库。
5. 运行 `curl -s http://127.0.0.1:8080/api/health`，核对 paper、connected、权益和监听地址。执行 `ssh -N -L 8080:127.0.0.1:8080 <用户>@<练习机>` 后通过本机浏览器登录。
6. 核对账户、行情和曲线，预览超限单确认被拦截，预览并提交测试限价单，核对订单 ID 并撤回。截取总览、历史订单和操作记录。重启并核对历史，部署上一版本再切回。向负责人提交仓库链接、标签、练习服务器、服务名 papertool.service、脱敏 health、截图和测试结果。
