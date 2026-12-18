# Klee 游戏厅接入说明

[固定游戏入口](https://klee-arcade.m1zukiii.chatgpt.site) 由 ChatGPT 网站「Klee 游戏厅」独立维护。当前注册了 `chess`。同一个游戏可以同时提供浏览器本地玩法和 Discord 联机玩法。

## 添加小游戏

1. 在机器人里实现规则和可恢复的状态。每次变更增加版本号。选择一个唯一的游戏标识，例如 `chess`。
2. 为它实现 [GameAdapter](bot/arcade.py)。`snapshot(seat, after)` 返回仅该玩家能看到的状态，版本未变时返回 None。`execute(seat, revision, data)` 验证当前玩家、频道、回合和输入，调用与 Discord 控件共用的游戏逻辑。非法请求抛出 ValueError。响应只携带这位玩家可以看的反馈。示例见 [ChessAdapter](bot/board/web.py)。
3. 在自己的 Cog 中创建一个 `Arcade(directory, adapter)`，上线后调用 `restore()`，卸载时 `await close()`。验证成员身份后才调用 `await arcade.open(game_id,channel_id,actor_id)`，把返回的链接通过 ephemeral 消息交给玩家。不要把链接放在公开频道或日志里。
4. 在游戏厅网站源码的 `lib/games/catalog.ts` 注册同一游戏标识、名称、指令、视图、输入与反馈结构。增加对应的界面和大厅卡片，通过 `useSeat` 接收快照和提交动作。不要从浏览器接收用户 ID、胜负结果或未经验证的状态。
5. 先发布兼容新类型的网站，再更新机器人。保留站点和原网址。测试越权、重复动作、掉线恢复及双方视角。

## 在小活动中启动

所有游戏复用同一个 [Discord 小活动入口](CHESS.md)。在机器人中通过 `await arcade.open_activity(game_id, channel_id, actor_id)` 取得同一座位的网页地址和一次性码，调用前必须检查参与者身份。以私密回复发送 `https://discord.com/activities/<应用 ID>?custom_id=klee-<座位码>` 和手动填码的备用入口。普通启动调用 `interaction.response.launch_activity()`，不能提前 defer。

游戏厅在 Discord 代理域名加载 Embedded App SDK。收到 READY 后，使用启动码向 `/api/arcade/join` 申请该游戏的玩家凭据，按返回的游戏标识打开对应页面。座位码只能兑换一次，三分钟后失效。不要在启动参数中放入玩家凭据或主机密钥。不要信任查询参数中的用户或频道信息。只需增加游戏规则、数据约定和界面，网站与机器人更新后继续使用原来的 Discord URL 映射。

## 同步约定

- 每位玩家有一个独立的临时通信记录，主机和玩家使用不同权限的随机凭证。机器人只向固定站点发出 HTTPS 请求。玩家网页只可以读取自己的视图并提交操作，没有直接覆盖局面的权限。
- 游戏服务器保留权威状态和用户映射。网址片段携带的临时凭证有操作权限，请勿转发。网页收取后会将它从地址栏移除。收到相同操作时依靠棋局版本避免重复落子。
- 当前适合回合制小游戏，每个座位至多一个待处理操作。活跃期间机器人约每 1.25 秒检查新操作，用户网页后台暂停刷新。网页闲置五分钟停止同步，链接最长两小时有效。对局未结束时可以重新领取。
