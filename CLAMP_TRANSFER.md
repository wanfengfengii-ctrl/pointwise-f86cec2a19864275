# 双夹交样办理接口

制作台的运输夹和工坊台的交样夹在一张实片上交接。夹口动作以本端持久记录的实办事实为准。两台沿用原服务与各自的库，台间只走 JSON HTTP。以下接口是新增办理接口，原制作、试装和签交接口见 README.md。

## 请求

- 在工坊台 `POST /clamp-transfers`，提交 `request_id`、`set_id`、`trial_id`、`handoff_id`。这里的 `request_id` 即交样号。仅受理未签交、只有一张原片且该片已通过试装的套样。试装须实际凭该制作交回件通过。同套只登记一次，登记受理后本套的首次签交即适用双夹要求。
- 在各自的台 `POST /clamp-transfers/{transfer_id}/close`，提交 `request_id` 和 `handoff_id`，记下本端实闭。工坊台一次验口实松后可用新号记同一夹的复闭。已经实松交件的运输夹不能复闭。
- 在要松夹的台 `POST /clamp-transfers/{transfer_id}/authorize`，提交 `request_id` 和 `handoff_id`。两夹实闭齐备时，任一台都可联网申请先松。交叉申请允许任一侧先获准。同一时刻两个相反的原请求不可同时获得可实松资格。等验口实松的一侧复闭并核到后，运输侧可继续。失答期间另一夹仍须履行已承担的承托责任。
- 在同一台 `POST /clamp-transfers/{transfer_id}/open`，提交与授权相同的 `request_id` 和 `handoff_id`。本台已经获准的原请求可在对端断联时实松。工坊台实松至多一次，仅供验口。运输夹实松后即交接完成，交样夹只可复领已办原执。

新增 POST 首次办成返回 201，原号同参复领返回 200。待核返回 202，可用原参续办。串件、同套另一登记号、动作失格或成功号改参返回 409。未知套、试装或交样号返回 404，字段错误返回 400。已知交样下提供与登记不同的制作交回号属于串件。办理号沿用原标识格式，按台和操作入口分别认定。原执在重开后同参可取回。待核或拒绝不添该次实夹动作。

`close`、`authorize` 和 `open` 的成功响应均包含 `receipt_id`、`transfer_id`、`request_id`、`set_id`、`handoff_id`、`trial_id`、`side` 和 `action`。`side` 是 `transport` 或 `delivery`，`action` 是对应的 `close`、`authorize` 或 `open`。按交样号 `GET /clamp-transfers/{transfer_id}` 可在两台分别查看已知办理。返回 `transfer_id`、`set_id`、`handoff_id`、`trial_id`、`side` 和本台 `events`。`events` 只列实闭、实松原执，按本台实际发生顺序排列。查询不产生授权、实夹动作或签交。

继续用 `POST /releases` 办正式签交。运输尚未实松或工坊欠交接依据时返回 202，`first_receipt` 为空。恢复联络后，同一签交请求可续办。通过原试装与搭接核验并核齐本次交接后，签件在原字段外增加 `clamp_transfer`，其中有 `transfer_id`、`transport_open` 实松原执和 `delivery_close` 承托实闭原执。验口在先时，承托实闭原执是验口后的复闭原执。签件仍沿原入口按原号读取和复领。普通套及既有签件的行为和字段照常。

## 请求样例与演练

用 rehearsal 样例原片 R，办完 `cut-R` 的制作和 `trial-R` 的通过试装。登记提交 `{"request_id":"C1","set_id":"rehearsal","trial_id":"trial-R","handoff_id":"handoff-cut-R"}`。制作和工坊分别以号 `TC`、`DC` 报闭夹。运输以号 `T` 申请并实松，工坊验口用号 `D`，复闭用号 `DC2`。这些动作的请求均带 `handoff_id` 为 `handoff-cut-R`。

- 两夹已闭、运输未松时提签交 Q，返回待核且无首执。运输端先获准，在断开两台间通信后松夹，扣住成功回包。此时交样夹不得产生实松。重开后若工坊仍欠依据，Q 继续待核。核回原运输实松后重提 Q，搭接仍是 `[10,0]`，签件有运输实松和交样闭夹原执。迟到的验口请求失格。
- 另起同样的套样，由工坊先获准并实松验口。扣住实松回包并重开，运输侧仍不得实松。工坊本地复闭，重新连通并核到复闭后办运输实松。此时签件列 `DC2` 和运输实松原执。旧验口请求复领原实松执。
- 两台从双闭状态同时申请验口与运输松夹。断开两台间通信，已经获准的原请求可兑现一次，两个请求不能同时实松。

## 运行

`.pointwise-runtime.json` 采用版本 1 的 API 清单。`setup` 登记参数数组列表，`start`、`verify`、`demo` 登记参数数组。启动按 `${POINTWISE_HOST}` 和 `${POINTWISE_PORT}` 接收地址和端口，只监听 `127.0.0.1`。清单启动器准备一套已通过试装的普通原片，以 `/trials/trial-R` 检查就绪。它在标准输出给出两台的地址。需要独立重开两台时，可以按 README.md 分开运行。

`python3.11 -B clamp_lab.py smoke` 检查 V1 普通签交失答复领与夹具双向断联。`python3.11 -B clamp_lab.py exercise` 在新增接口实现后经真实 HTTP 走上述双夹场景。失败以非零状态退出。交付后的运行核验应覆盖双夹请求，演示应展示实办及签交依据。
