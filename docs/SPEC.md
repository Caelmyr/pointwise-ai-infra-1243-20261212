# 终端传输与门禁接口

## CMF2 二进制格式

每帧由 13 字节固定头、JSON 负载和 4 字节校验尾依次组成。整数均使用大端序。

| 字节区间（帧内） | 内容 |
|---|---|
| `[0, 4)` | ASCII `CMF2` |
| `[4, 5)` | 编码标签，1 为 UTF-8，2 为 GB18030，3 为 Big5 |
| `[5, 7)` | ASCII 终端地址 `Q1` 至 `Q9` |
| `[7, 9)` | 无符号终端序号，从 1 开始 |
| `[9, 13)` | 无符号负载长度，范围 1 至 4096 |
| `[13, 13 + length)` | 单个编码 JSON 对象 |
| `[13 + length, 17 + length)` | 对固定头及其负载计算的 CRC32 |

JSON 对象字段为 `voyage`、`container`、`destination` 和 `gross_kg`。箱号使用四位大写字母及七位数字，保留前导零。重量使用 1 至 70000 的整数千克。一个报文中的各帧可以来自不同终端。终端通过帧头标明本帧编码，收件时按同一舱单的已登记编码查验。

范围按整个报文的绝对字节坐标报告，采用半开区间。符合长度上限的完整帧即使 CRC 失败也按其声明长度隔离，随后继续扫描。超限长度和缺少固定头的输入记为格式异常。帧头声明了可接受的长度但报文提前结束时，剩余字节作为截断故障记录。`bounded_frame` 表示 CRC 错误带有合法地址和长度，可用于核对重发位置。CRC 用于传输误码检查。

## 补传

补传以首次收件摘要、绝对半开区间和替换字节为输入。替换必须是恰好一帧且 CRC 正确，并核对长度、CRC、码头、序号、编码、航次与名册箱号。通过后只把该区间对应的证据并入有效视图，未损坏箱的字段、身份和原始范围不变，首次收件行（含拒收）保持可查。相同字节重试幂等，同区间不同字节或重叠区间为冲突。有效摘要由原始摘要与全部已采用区间确定性派生；`active_manifest` 仍指向原始收件行。

## 舱单登记与收件

登记对象含 `manifest`、`voyage`、正整数 `generation` 与 `terminals`。每个终端条目含 `terminal`、`encoding` 和 `containers`。`containers` 是该终端按序号排列的箱号，且箱号在整张舱单只出现一次。接收台最多容纳 20,000 个已登记箱，单次提交上限 16 MiB 和 60,000 个帧事件。

输入报文以 `manifest` 和原始字节的 SHA-256 摘要标识。收件报告记录所有可采用的箱子、重复帧、冲突帧、未确认箱以及接收字节统计。正常重复帧只计一次。有效身份相同而内容不同时，涉及的箱不进入有效清单。数据完整后，代次严格递增的舱单成为当前放行范围。同一代有多个完整报文时，先采用的完整报文继续作为放行依据。

## HTTP 请求

| 方法及路径 | 输入 |
|---|---|
| `GET /healthz`、`GET /routes`、`GET /active` | 无 |
| `GET /inspection` | 查询参数 `manifest`，可加 `digest`、`effective=1` |
| `GET /audit` | 查询参数 `manifest` |
| `GET /policy` | 无 |
| `POST /plans` | 舱单登记 JSON |
| `POST /submit` | 查询参数 `manifest`，请求体为 CMF2 二进制 |
| `POST /repair` | 查询参数 `manifest`、`digest`、`start`、`end`，请求体为替换帧字节 |
| `POST /policy` | JSON `policy`（`per_box_first` 或 `whole_voyage_wait`） |
| `POST /permit` | JSON `voyage`、`manifest`、`container` |
| `POST /reserve` | JSON `permit_id`、`voyage`、`manifest`、`container` |
| `POST /redeem` | JSON `appointment_id`、`voyage`、`manifest`、`container` |
| `POST /seal` | JSON `voyage`、`manifest` |
| `POST /verify` | JSON `permit_id`、`voyage`、`manifest`、`container` |

HTTP 200 业务结果中，`issued`、`sealed`、`reserved`、`redeemed` 或 `permitted` 为 `false` 表示门禁拒绝，具体原因见 `reason`。语法错误返回 400，未知资源返回 404，登记或补传冲突返回 409，补丁校验失败返回 422，请求过大返回 413。许可和封签通过 `source_digest` 指向其采用的收件报文。门禁日志保留首次签发的标识和时间。

## 门禁政策与预约

政策持久化在门禁台账中。逐箱先行只在缺口期间对已验证箱签发临时查验许可，整航次等待只用已采用的完整旧舱单办理。两种政策都禁止为缺口中的舱单签发正式许可或整航次封签。预约核销只接受 `inspection` 用途，并核验凭证绑定的航次、代次、箱号与用途。同一箱同一用途只有一条预约；已核销预约跨补传与重启仍返回原回执，不新增预约也不改变证据来源。
