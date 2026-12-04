# 桥西皮影工坊交样服务

社区剧组送来供周末排练的影偶纸样。纸样师冻结版尺，制作师按清单切片打孔并交回，试装师测量实片，领班领取真正合格且可搭接的整套样片。已有套片沿用开工时的版尺。纸样修订使用新版本号。

## 本机运行

需要 Python 3.11 标准库。完整回归通过平台提供的 `python3.11 -B check_project.py` 运行。直接运行套件可用 `python3.11 -B -m unittest discover -s tests -t .`。`python3.11 -B demo.py` 会在独立临时目录启动两台环回 HTTP 服务，走完拆片、返切、实际接合、签交和重开的流程，输出实测结果和手算对照。

分开启动两台时，在两个终端从项目根目录执行以下命令。把参数中的数据库路径保留在各自独立文件中，重开时复用原路径。

```sh
python3.11 -B -m assembly.service --db workshop.sqlite --port 8060 --cut-url http://127.0.0.1:8061
python3.11 -B -m cut.service --db cut.sqlite --port 8061 --workshop-url http://127.0.0.1:8060
```

两端接受 JSON 对象。POST 使用 `Content-Type: application/json`。工作标识最多 96 字符，使用 ASCII 字母、数字、点、下划线和连字符，首字符为字母或数字。片号在整套内唯一。各类办理号在各自入口范围内唯一。更换连接和重新启动服务都不改变已提交业务身份。

## 一天的办理方式

1. 纸样师用 `POST /patterns/freeze` 冻结具名片位、测点和搭接基准，使用 `POST /sets/init` 给本套确定版号和原片位。样例请求见 `samples/rehearsal.json` 的 `revision` 和 `set`。
2. 制作师提交原片责任，领取接件号以及按版尺排列的切点、打孔项目。
3. 制作师用实际片号交回完整制作核对记录。交回固定接件、原版和责任出处，试装台可查领。
4. 试装师登记样架、最近有效校核和该片的本次占用。归还完成后样架可供下一任次使用。
5. 试装师输入具名整数读值。试装台保存原读值、校正值、逐点偏差、裁决与归还。
6. 合格片保存通过证据；超差片正式拆为两片或返切一片。后继要求完整分配原片的搭接端点。正式决定提交后独立送办，制作后再次试装。
7. 领班按整套号和签交号查看结齐。后继还在送办、制作或试装时，可继续办理其他实际到手的支线。
8. 当前末片全通过时核对每一条实测搭接。签存以一笔工坊事务固定末片、试装、接合、替换关系和首执。
9. 领班通过原签交号取回待齐状态或整个固定件，据实际片号备料排练。

## 工坊 HTTP 接口

| 方法和路径 | 输入及结果 |
| --- | --- |
| `POST /patterns/freeze` | `revision_id`、`pieces`、`joints`。首次返回 201，冻结版同内容复领 200，同版号改内容 409。 |
| `GET /patterns/{revision_id}` | 整份冻结版尺。 |
| `POST /sets/init` | `set_id`、`revision_id`、有序的 `roots` 和对象 `configuration`。所有搭接端点的根片位必须在 `roots`。首次保存返回 201，已知整套号返回首次配置及 200。 |
| `GET /sets/{set_id}` | 已保存的整套配置。 |
| `GET /duties/{set_id}/{piece_id}` | 责任和冻结片位规格。责任包含套号、片号、版号、片位、根片位、直接原片、正式决定和端点归属。原片的直接原片和决定为空。 |
| `POST /bench/fixtures` | `fixture_id`、可覆盖片位 `slots`、可测名称 `points`。首次保存返回 201，相同规格复领 200。 |
| `POST /bench/calibrations` | `calibration_id`、`fixture_id`、整数坐标 `offset`。首次保存返回 201，相同校核复领 200。新号记录的最近校核供下一次占用固定。 |
| `POST /bench/use` | `trial_id`、`fixture_id`、`set_id`、`piece_id`。返回固定占用、交回凭据和校核依据，首次 201，复领 200。 |
| `GET /bench/uses/{trial_id}` | 占用及归还；仍在占用时 `return` 为空。 |
| `POST /trials` | `request_id`、`set_id`、`piece_id`、`revision_id`、具名 `readings`。`request_id` 对应占用的 `trial_id`。超差时加入 `decision`。正式提交返回 201，同参复领并续办返回 200。 |
| `GET /trials/{request_id}` | 正式试装、偏差、样架归还及后继。 |
| `POST /trials/{request_id}/dispatch` | `delivery_id`、有序 `piece_ids`。对该次决定的指定后继续送，逐支返回接件或未查实。 |
| `POST /releases` | `request_id`、`set_id`。未齐返回 202，首次签交 201，原签件复领 200。 |
| `GET /releases/{request_id}` | 当前待齐或固定签交件，已知请求返回 200。 |

每个 `pieces` 项含 `name`、`width`、`height`、`origin`、`outline` 和 `holes`。轮廓点按切片顺序录入，至少三个不同点并围出非零有向面积。测点含 `name`、`point` 和 `tolerance`，每片内名称唯一。尺寸为正整数，点位在尺寸内，轮廓和孔可用零坐标与零容差。每条搭接含 `name`、`left`、`right`、`target` 和 `tolerance`，端点以各自的 `slot` 和 `hole` 表示。

正式替换决定形如 `{"kind":"recut","children":[{"piece_id":"A-prime","slot":"A2","anchors":{"hinge":"hinge"}}]}`。拆片使用 `split` 和两个不同新片号，返切使用 `recut` 和一个新片号。每个后继引用同套的冻结片位，实片编号独立于片位，返切可再次选用同一片位。`anchors` 的键是此分支继承的根片孔名，值是该后继上的实际孔名。父片持有的端点在后继间恰好分配一次。若没有搭接端点，可用空对象。合格提交省略 `decision`。通过 `?delivery=defer` 可先提交正式裁决，再分批送办。送办方式属于传输选择，同一正式办理号可用原请求正文恢复默认送办。制作已提交而回包未查到时，按原决定重投会复认同一实际接件。成功接件只意味着开始制作，齐备仍需要实片交回和通过。

## 制作台 HTTP 接口

| 方法和路径 | 输入及结果 |
| --- | --- |
| `POST /cuts/accept` | `request_id`、`set_id`、`piece_id`。核实原片或正式后继，返回 `intake_id`、`duty`、`plan`。首件 201，同号同参或同责任经其他号复认均返回原件及 200。复认所用办理号也可查回。 |
| `GET /intakes/{request_id}` | 按办理号读取固定接件。 |
| `POST /cuts/return` | `intake_id`、`set_id`、`piece_id`、`production`。`production` 记录按清单完成的有序 `outline` 和 `holes`，各条含 `name` 和 `point`。首次交回 201，同件重交 200，归属始终使用实际首接件号。 |
| `GET /handoffs/{set_id}/{piece_id}` | 固定的实际制作和交回凭据。 |

## 计算和失败语义

左上原点，横轴向右、纵轴向下，每格一毫米。样架校核 `offset` 从原始实测中逐轴减去；每点用校正值减冻结目标，输出逐轴绝对差和其中最大值，最大值等于容差仍通过。搭接取两孔校正后的实测值，各加自己的冻结片位 `origin` 后作右减左。该相对位移再减冻结目标位移，以最大轴绝对差比较搭接容差。样例孔 `(3,7)` 的原读数 `(6,6)` 扣掉 `(2,-1)` 后为 `(4,7)`，单片容差为 1 时通过。若 B 的共同网格位置因偏移变为 `(14,7)`，A 仍为 `(3,7)`，相对位移为 `(11,0)`，而目标为 `(10,0)`、容差为 0，则整套拒签。末片按原片位和正式后继顺序列出。

请求结构、坐标、缺测或非法配置返回 400；未知版、责任、未交回片或未知办理号返回 404。办理号冲突、错片、错版、样架不合用、超差未定后续和接合不符返回 409，响应含 `error` 和相关业务详情。样架占用校验失败保留已有有效占用。制作台不可达时，已记入的试装裁决仍可查询，无法查实的送办列为 `unconfirmed`；依赖制作事实的直接请求可返回 503。签交待齐时 `pieces` 为空且 `first_receipt` 为空。GET 刷新待齐信息，正式签发由 POST 办理。提交失败返回 503，事务回滚且无新增成功件或首执，原号可重试。已签内容从签存快照读回。

`tests/test_prepare.py` 覆盖 v1–v2 及初始化、非对称清单、错片和非法尺寸。`tests/test_fit.py` 覆盖 v3–v5、v7 及测点、样架、版号、返切出处、实际复认和交回。`tests/test_release.py` 覆盖 v6、v8 及延后办理、实测搭接、签存提交失败、重开和未知号。
