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

## 舱单登记与收件

登记对象含 `manifest`、`voyage`、正整数 `generation` 与 `terminals`。每个终端条目含 `terminal`、`encoding` 和 `containers`。`containers` 是该终端按序号排列的箱号，且箱号在整张舱单只出现一次。接收台最多容纳 20,000 个已登记箱，单次提交上限 16 MiB 和 60,000 个帧事件。

输入报文以 `manifest` 和原始字节的 SHA-256 摘要标识。收件报告记录所有可采用的箱子、重复帧、冲突帧、未确认箱以及接收字节统计。正常重复帧只计一次。有效身份相同而内容不同时，涉及的箱不进入有效清单。数据完整后，代次严格递增的舱单成为当前放行范围。同一代有多个完整报文时，先采用的完整报文继续作为放行依据。

## HTTP 请求

| 方法及路径 | 输入 |
|---|---|
| `GET /healthz`、`GET /routes`、`GET /active` | 无 |
| `GET /inspection` | 查询参数 `manifest`，可加 `digest` |
| `GET /audit` | 查询参数 `manifest` |
| `POST /plans` | 舱单登记 JSON |
| `POST /submit` | 查询参数 `manifest`，请求体为 CMF2 二进制 |
| `POST /permit` | JSON `voyage`、`manifest`、`container` |
| `POST /seal` | JSON `voyage`、`manifest` |
| `POST /verify` | JSON `permit_id`、`voyage`、`manifest`、`container` |

HTTP 200 业务结果中，`issued`、`sealed` 或 `permitted` 为 `false` 表示门禁拒绝，具体原因见 `reason`。语法错误返回 400，未知资源返回 404，登记冲突返回 409，请求过大返回 413。许可和封签通过 `source_digest` 指向其采用的收件报文。门禁日志保留首次签发的标识和时间。
