# Kleebot 国际象棋

## 在 Discord 里玩小活动

应用所有者只需配置一次。已更新机器人的主人可以在未启用小活动时输入 `/游戏厅`，点「设置网址」和「启用小活动」直达对应页面。固定网址由游戏厅托管，重启 Klee 后无需改地址，电脑上无需运行隧道或额外的前端服务。

1. 打开 [Discord Developer Portal](https://discord.com/developers/applications)，选择运行 Klee 的应用。在 [Activities → URL Mappings](https://discord.com/developers/applications/select/embedded/url-mappings) 设置根路径，Prefix 填 `/`，Target 填 `klee-arcade.m1zukiii.chatgpt.site`，不写 https://，保存。若有旧的 /api 映射，请确认不会把 /api/arcade 转到其他服务。
2. 在 [Activities → Settings](https://discord.com/developers/applications/select/embedded/settings) 打开 Enable Activities，保留 Web，手机使用时勾选 iOS 或 Android，保存。保留默认的 Launch 入口。使用固定站点时无需填写 Client Secret。若此前已开启本机托管，请先关闭 `KLEE_CHESS_ACTIVITY`。
3. 在机器人原频道运行 `/更新` 并通过 `/更新状态` 确认。已安装这一版的机器人在修改开关后重启即可。机器人启动时检测 Discord 的小活动标记。

直接发 `/游戏厅` 即可在 Discord 里打开大厅，选择难度开始单人练习。已经用 `/国象` 开局的玩家，点对局下方的「小活动」，在仅自己可见的消息中点「进入对局」。好友应战后双方各自操作一次。若只看到大厅，点「输入座位码」，粘贴这条消息中的 16 位码。若链接未唤起客户端，也可点「频道内启动」再输入码。

座位码三分钟有效，只能使用一次。请勿转发座位码或链接。重新领取后旧座位停止同步，棋局仍保留。未验证的小活动只适合少于 25 人的服务器测试，可在 App Testers 添加朋友并让他们接受邀请。遇到权限限制时，双方可以分别使用小活动、网页或消息菜单，棋局互通。详见 [Discord 小活动测试说明](https://support-dev.discord.com/hc/en-us/articles/21204493235991-How-Can-Users-Discover-and-Play-My-Activity)。

## 直接打开网页棋盘

Windows 自维护版更新后，在 Discord 输入 `/国象`，有群友时请等对方应战。每个人点棋局消息下的「网页棋盘」，再点仅自己可见的「进入我的棋盘」。界面在浏览器中打开。点击或拖动棋子即可走棋，也可以随时回 Discord 继续。无需安装前端组件、配置 Discord OAuth、购买域名、打开端口或运行隧道。

[Klee 游戏厅](https://klee-arcade.m1zukiii.chatgpt.site) 是固定入口。未启用小活动时，`/游戏厅` 会返回网页入口。新版 Windows 控制台也可以打开它。单独访问首页可以本地练习，和 Discord 对局相互独立。使用浏览器内置棋手，进度存在当前浏览器中。

- 专属链接相当于该玩家的操作权限，请勿转发。两小时后失效，网页闲置五分钟后可能断开。重开请回棋局消息点「网页棋盘」。重新领取会让旧链接停止同步。
- 使用 Discord 同步棋局时，Klee 需要保持在线。机器人主动连固定网址，重启后会尝试恢复有效链接。未打开网页版的棋局照常在本机运行。
- 机器人发给游戏厅的棋局快照只含当前玩家所需的棋局、操作和结果。快照不含 Discord 用户、频道、服务器 ID 或 Bot Token。小活动启动时，Discord 会向内嵌页面提供启动上下文。网站不公开房间列表。临时记录到期后停止提供，下次发布棋局快照时清理。
- 只想使用原生控件时可以在启动环境中设 `KLEE_WEB_GAMES=0` 并重启。网页不可用时仍可走棋。
- 后续接入小游戏的步骤见 [ARCADE.md](ARCADE.md)。

## 在 Discord 里开局

Windows 自维护版在原频道执行 `/更新`，用 `/更新状态` 确认安装成功。其他部署方式按平时的流程更新依赖并重启。Klee 在开局频道需要查看频道、发送消息、嵌入链接和添加附件的权限。在帖子里还需要帖子内发言权限。

| 想做什么 | 操作 |
| --- | --- |
| 跟 Klee 练习 | `/国象` 或 `/chess`。不填对手，默认轻松，也可以选标准或挑战 |
| 和群友下 | `/国象 对手:@群友` 或 `/chess opponent:@群友`。对方点「应战」后开局，邀请五分钟有效 |
| 走棋 | 在图片下方选棋子，再点落点。只有你能看到候选走法。需要换棋子时回到原消息再选一次 |
| 找回棋局 | 在原频道再次输入 `/国象`，已删除的棋盘会自动补发 |
| 复盘 | 点「导出棋谱」保存 PGN，可导入常用分析棋盘 |

发起人执白。所有对局都不计分、不计时。每人在同一频道可以有一盘进行中的棋，邀请在应战前只占用发起人的位置。群友局允许提和，认输需要确认。提示和悔棋只对陪练开放，悔棋会退回你上次落子前。

支持易位、吃过路兵、四种升变、将死、逼和和子力不足。这里采用休闲对局规则，第三次出现相同局面或实际走满五十回合未吃子且未动兵时自动判和。

棋盘使用本地规则和电脑棋手，不调用聊天模型。可以把 `KLEE_STOCKFISH` 设成可信的 Stockfish 可执行文件绝对路径，也会查找系统 PATH 和 `/usr/games/stockfish`。找不到或引擎超时会改用内置棋手。三个档位没有标定 Elo。

## 可选的本机自托管模式

使用上方的固定游戏厅时请跳过这一节。只有希望自己托管前端和授权服务时才需要以下步骤。自托管和固定游戏厅不能同时使用同一条 Discord 根路径映射。

### 准备前端

在含有 `bot/board/frontend` 的新版源码根目录运行以下命令，使用带 npm 的 Node.js。Windows 自维护版的实际源码在 `.klee-local/releases/<版本>/` 下。

```sh
npm --prefix bot/board/frontend ci --ignore-scripts
npm --prefix bot/board/frontend run build
```

将生成的 `bot/board/frontend/sdk.js` 复制到**原安装目录配置的** `KLEE_DATA_DIR` 下并改名为 `chess-sdk.js`。Windows 默认是原安装目录下的 `data/local-test/chess-sdk.js`，Docker 默认是宿主机的 `data/chess-sdk.js`。这样切换版本也能复用。直接从源码启动时可以保留在生成位置。更新 SDK 依赖后重新构建并复制即可。

### 配置服务和 Discord

1. 在 [Discord 开发者后台](https://discord.com/developers/applications) 选择 Klee 现有的应用。检查 OAuth2 的 Redirects 已配置，若为空可按 [Discord 官方示例](https://docs.discord.com/developers/activities/building-an-activity) 添加 `https://127.0.0.1`。保留原有回调地址。
2. 在运行机器的 `.env.local` 或 Docker 的 `.env` 里添加以下配置。使用该应用 OAuth2 页面的 Client Secret。Bot Token 继续由原配置管理。密钥只放在本机服务端，切勿发送到频道、写进前端或提交到仓库。

   ```dotenv
   KLEE_CHESS_ACTIVITY=1
   KLEE_CHESS_CLIENT_SECRET=
   KLEE_CHESS_PORT=8787
   ```

3. 重启 Klee。默认只监听 `127.0.0.1:8787`。Docker 可使用 `docker compose -f docker-compose.yml -f docker-compose.chess.yml up -d --build`，容器内监听所有接口，宿主机只映射本地回环端口。确认 `http://127.0.0.1:8787/api/config` 仅返回应用 ID。
4. 通过 HTTPS 反向代理或隧道把一个独立域名映射到这个端口，只转发棋盘服务。在开发者后台的 Activities → URL Mappings 里填前缀 `/` 和对应的公网主机名，然后在 Activities → Settings 开启 Enable Activities。按需启用桌面端和移动端。测试期如受应用可见性限制，请按 Discord 后台的测试成员设置处理。
5. 在 Discord 里用 `/国象` 开始或刷新棋局，点「内嵌棋盘」并授权基本身份。群友局要先应战。两人分别在同一频道里打开即可。若服务配置缺失或端口被占用，仍能使用消息里的控件。

### 数据和测试

- `KLEE_DATA_DIR/chess.sqlite3` 保存双方 Discord ID、频道、消息 ID、棋步、状态和结果，重启后可继续。导出的 PGN 使用两位玩家的数字 ID。群内棋盘公开，选子、提示和棋谱下载回执仅对操作者显示。
- 服务端使用 Discord OAuth2 `identify` 验证座位。网页会话只保存在内存中，两小时后或重启后需重开。服务只提供棋盘文件与对局接口。
- 在已安装依赖的环境中运行 `python -m unittest discover -s tests -v`。测试会模拟 Discord 登录和消息，无需真实服务器或密钥。
