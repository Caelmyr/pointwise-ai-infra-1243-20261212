# ManifestFlow 港口舱单接收台

## 本地运行

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m manifestflow demo --read-size 1
PYTHONPATH=src python3 -m manifestflow bench --records 1000 --runs 5
PYTHONPATH=src python3 -m manifestflow fuzz --seed 778 --rounds 80
```

使用 Python 3.11 或更高版本，运行依赖为标准库。`demo` 在临时数据库中接收前一航次、检查当前航次的坏帧、按字节范围补传 Q3，再推进放行并重新打开数据库读取门禁台账。`bench` 的峰值为单轮接收的 `tracemalloc` 峰值，P95 和吞吐来自独立计时轮次。

## 接收、补传与读回

以下命令在工作目录创建运营样例和 SQLite 记录。`sample` 使用空目录，并输出每帧的绝对字节范围。示例中 Q3 帧位于坏帧，其范围由 `sample` 的 `fault_range` 与收件报告的 `faults[].range` 给出（当前样例为 `[226, 328)`，即 102 字节）。

```bash
export PYTHONPATH=src
python3 -m manifestflow sample ./exchange
python3 -m manifestflow --db ./dispatch.sqlite register exchange/old-plan.json
python3 -m manifestflow --db ./dispatch.sqlite submit MFT-SHA-777 exchange/previous.cmf
python3 -m manifestflow --db ./dispatch.sqlite register exchange/next-plan.json
python3 -m manifestflow --db ./dispatch.sqlite submit MFT-SHA-778 exchange/damaged.cmf --read-size 7
python3 -m manifestflow --db ./dispatch.sqlite inspection MFT-SHA-778
python3 -m manifestflow --db ./dispatch.sqlite repair MFT-SHA-778 <damaged-digest> 226 328 exchange/q3-repair.cmf
python3 -m manifestflow --db ./dispatch.sqlite permit V778 MFT-SHA-778 CNCU2100004
python3 -m manifestflow --db ./dispatch.sqlite seal V778 MFT-SHA-778
python3 -m manifestflow --db ./dispatch.sqlite audit MFT-SHA-778
```

`inspection <manifest> --digest <digest>` 查指定报文，省略摘要则查最近首次接收的报文；默认返回**首次收件原样**的报告，因此补传后原拒收证据仍可查，`--effective` 返回叠加已采用补丁后的有效视图。`active` 查询门禁正在采用的舱单及证据。`verify <permit-id> <voyage> <manifest> <container>` 核验已签发许可的范围和当前有效性。历史许可与预约可在 `audit` 查询。

### `repair`：按原始字节范围补传

```
manifestflow --db <db> repair <manifest> <digest> <start> <end> <replacement-file>
```

- `<digest>` 是**首次收件**（受损报文）的 SHA-256，即收件报告/`inspection` 输出的 `digest`。
- `<start> <end>` 是该报告 `faults[].range` 给出的绝对半开区间；`<end> - <start>` 必须等于替换文件字节数。
- 替换内容必须是**恰好一帧**且 CRC 正确，并逐项核对：长度、CRC、码头地址、序号、编码、航次与名册箱号。任何一项不符都返回错误且不推进采用范围。
- 只替换该范围对应的缺失证据；未损坏箱的字段、身份与原始范围保持不变，原报文行（含 CRC 拒收）继续可查。
- 相同字节重复补传不会产生第二次采用（`replayed: true`）；同一范围不同字节返回 409 冲突；与其他已采用区间重叠也返回冲突。

返回字段：

| 字段 | 含义 |
|---|---|
| `repaired` | 恒为 `true`（补传入口成功受理） |
| `adopted` | 该补丁是否成为当前采用范围的一部分 |
| `replayed` | 是否命中已有补丁（幂等重试） |
| `patch` | `range`、`frame_digest`、`replacement_digest`、`terminal`、`sequence`、`container`、`reason` |
| `inspection` | 叠加全部已采用补丁后的有效报告（见下） |
| `active_manifest` / `active_digest` | 当前采用舱单及原始收件摘要 |

有效报告在首次报告基础上增加：`repaired_from`（首次收件摘要）、`repairs[]`（每个已采用区间）、新的 `digest`（原始摘要 + 补丁的确定性派生值），并重算 `accepted`、`missing`、`faults`、`conflicts`、`cargo_totals` 与 `receiver_notes`。`active_manifest` 指针始终引用原始收件行；许可与封签的 `source_digest` 也指向它。

## 门禁政策

政策持久化在数据库中，可用 `policy` 查看或切换，重启后行为一致：

```bash
python3 -m manifestflow --db ./dispatch.sqlite policy                       # 读取
python3 -m manifestflow --db ./dispatch.sqlite policy per_box_first         # 逐箱先行（默认）
python3 -m manifestflow --db ./dispatch.sqlite policy whole_voyage_wait     # 整航次等待
```

- **逐箱先行 `per_box_first`**：缺口期间只给已有合格证据的箱签发临时查验许可（`kind: temporary`，绑定该箱的 `source_digest`），缺证箱返回 `no_verified_evidence`。门禁可用临时许可办理一次查验预约。旧航次许可保留供查账。补齐后切换新航次，按箱签发正式许可并允许整航次封签。
- **整航次等待 `whole_voyage_wait`**：缺口期间继续用旧的完整舱单办理预约，新航次箱（含已验证箱）返回 `manifest_not_active` 等待补齐。

两种政策均禁止为缺口中的新舱单签发正式许可或整航次封签（`manifest_incomplete` 或 `manifest_not_active`）。

### `permit`、`reserve`、`redeem`、`verify`

```bash
python3 -m manifestflow --db ./dispatch.sqlite permit  V778 MFT-SHA-778 CNCU2100001
python3 -m manifestflow --db ./dispatch.sqlite reserve <permit-id>  V778 MFT-SHA-778 CNCU2100001
python3 -m manifestflow --db ./dispatch.sqlite redeem  <appointment-id> V778 MFT-SHA-778 CNCU2100001
python3 -m manifestflow --db ./dispatch.sqlite verify  <permit-id>  V778 MFT-SHA-778 CNCU2100001
```

`permit` 返回 `issued` 与 `permit`（`permit_id`、`manifest`、`voyage`、`generation`、`container`、`kind`（`formal`/`temporary`）、`purpose`、`issued_at`、`source_digest`）。`reserve` 独立核验许可绑定的航次、代次、箱号与用途，返回 `reserved` 与 `appointment`（`appointment_id`、`status`（`reserved`/`redeemed`）、`source_digest` 等）；同一箱同一目的只保留一条预约。`redeem` 将预约一次性置为 `redeemed` 并返回原回执；重复出示返回同一条回执（`replayed: true`），不会新增预约或改变证据来源。`verify` 返回 `permitted`、`permit` 以及该箱的 `appointment`（若有），已核销预约在补传并重启后仍可读回。过时代次或已失效证据的许可不能领取新预约，临时预约不替代该箱在完整舱单中的正式许可。

预约核销只接受查验用途（`purpose: inspection`）；航次、箱号或用途与凭证不符时拒绝。错误的航次或箱号也不能领取许可。正式许可与整航次封签按首次签发的标识幂等。

## HTTP

```bash
PYTHONPATH=src python3 -m manifestflow --db ./dispatch.sqlite serve --port 24721
curl http://127.0.0.1:24721/routes
```

提交二进制由 `POST /submit?manifest=MFT-SHA-778` 接收，并要求 `Content-Length`。补传用 `POST /repair?manifest=<m>&digest=<d>&start=<s>&end=<e>`，请求体为替换帧原始字节。注册用 `POST /plans` 提交 UTF-8 JSON；`POST /policy` 提交 `{"policy": "per_box_first"}` 或 `{"policy": "whole_voyage_wait"}`。预约与核销分别用 `POST /reserve`、`POST /redeem`。门禁业务请求和响应见 [接口规范](docs/SPEC.md)。内网服务由上游系统控制客户端访问权限。

## 可选容器运行

```bash
docker compose up --build -d
curl http://127.0.0.1:24721/healthz
docker compose down
```

服务把接收记录写入 `dispatch-data` 数据卷。镜像构建只复制应用源码，运行期不需要访问包仓库。
