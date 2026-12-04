# 为现有纸面交易台增加可选的公网 HTTPS 入口

目标分支 `main` · 功能分支 `feat/public-https-entry` · 功能提交 `9e65f7f`

## 改动

- 增加可选配置 `PUBLIC_ORIGIN=https://43.198.212.135`。设置后，应用接受该公网 IP 的 Host，并要求本机反向代理传入 HTTPS 协议标记。容器仍绑定 `127.0.0.1:8080`。
- 公网写入请求须提供匹配的 HTTPS Origin。登录和退出的公网会话 Cookie 均带 Secure、HttpOnly 和 SameSite=Strict。登录继续要求账号、口令和 TOTP。
- 公网健康接口要求登录，服务器本机健康检查和原 SSH 隧道访问仍可使用。
- 公网发布改变了原任务书的访问方式。启用前由负责人确认变更。现有登录凭证拥有同一个 Alpaca Paper 账户的交易权限。

## 验证

- `python -m unittest discover -s tests -t .`，13 项离线测试通过。
- `git diff --cached --check` 通过。
- HTTP 测试覆盖本机和代理 HTTPS 登录、拒绝缺失的 HTTPS 转发标记、拒绝缺失或错误的 Origin、匿名公网健康请求返回 401，以及登录和退出 Cookie 的 Secure 标记。两种入口都验证了订单仍需先预览再确认。
- 部署后待验收：从外网访问配置的 IP，确认浏览器信任证书，验证登录、退出和匿名访问限制，再确认原 SSH 隧道及服务器本机健康检查可用。当前测试使用假的 Alpaca 响应和本机 HTTP 服务模拟代理头。

## 改动文件

- `.env.example` 增加空的 PUBLIC_ORIGIN 配置项。
- `papertool/app.py` 增加公网入口、请求来源及会话校验。
- `tests/test_http.py` 覆盖本机与公网入口的 HTTP 流程。

## 回滚

- 若需立即关闭公网入口，停用 Nginx 中该 IP 的反向代理站点并重新加载配置。清空服务器环境文件的 PUBLIC_ORIGIN 后重新部署，使配置生效。
- 若需回滚代码，关闭公网代理，再用发布脚本部署上一已验证标签。保留 SQLite 数据目录，核对发布记录和本机健康接口。

## AI 参与范围与人工核对

Codex 完成应用配置、HTTP 层改动与测试，并执行本地测试。人工审阅请重点核对代理覆盖 X-Forwarded-Proto、浏览器 Origin 一致性、Cookie 属性及公网健康接口权限。实际 IP 证书与服务器部署待验收。

## 审阅意见与处理

| 同学的行级审阅意见 | 处理方式 | 修复提交与验证 |
| --- | --- | --- |
| 待填写 | 待填写 | 待填写 |
| 待填写 | 待填写 | 待填写 |
