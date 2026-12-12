# ManifestFlow 港口舱单接收台

## 本地运行

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m manifestflow demo --read-size 1
PYTHONPATH=src python3 -m manifestflow bench --records 1000 --runs 5
PYTHONPATH=src python3 -m manifestflow fuzz --seed 778 --rounds 80
```

使用 Python 3.11 或更高版本，运行依赖为标准库。`demo` 在临时数据库中接收前一航次、检查当前航次的坏帧、通过完整补交推进放行，并重新打开数据库读取门禁台账。`bench` 的峰值为单轮接收的 `tracemalloc` 峰值，P95 和吞吐来自独立计时轮次。

## 接收、签发与读回

以下命令在工作目录创建运营样例和 SQLite 记录。`sample` 使用空目录，并输出每帧的绝对字节范围。

```bash
export PYTHONPATH=src
python3 -m manifestflow sample ./exchange
python3 -m manifestflow --db ./dispatch.sqlite register exchange/old-plan.json
python3 -m manifestflow --db ./dispatch.sqlite submit MFT-SHA-777 exchange/previous.cmf
python3 -m manifestflow --db ./dispatch.sqlite register exchange/next-plan.json
python3 -m manifestflow --db ./dispatch.sqlite submit MFT-SHA-778 exchange/damaged.cmf --read-size 7
python3 -m manifestflow --db ./dispatch.sqlite inspection MFT-SHA-778
python3 -m manifestflow --db ./dispatch.sqlite permit V777 MFT-SHA-777 CNCU2000000
python3 -m manifestflow --db ./dispatch.sqlite submit MFT-SHA-778 exchange/complete.cmf
python3 -m manifestflow --db ./dispatch.sqlite permit V778 MFT-SHA-778 CNCU2100004
python3 -m manifestflow --db ./dispatch.sqlite seal V778 MFT-SHA-778
python3 -m manifestflow --db ./dispatch.sqlite audit MFT-SHA-778
```

`inspection <manifest> --digest <digest>` 查指定报文，省略摘要则查最近首次接收的报文。`active` 查询门禁正在采用的舱单及证据。`verify <permit-id> <voyage> <manifest> <container>` 核验已签发许可的范围和当前有效性。历史许可可在 `audit` 查询。

## HTTP

```bash
PYTHONPATH=src python3 -m manifestflow --db ./dispatch.sqlite serve --port 24721
curl http://127.0.0.1:24721/routes
```

提交二进制由 `POST /submit?manifest=MFT-SHA-778` 接收，并要求 `Content-Length`。注册用 `POST /plans` 提交 UTF-8 JSON。门禁业务请求和响应见 [接口规范](docs/SPEC.md)。内网服务由上游系统控制客户端访问权限。

## 可选容器运行

```bash
docker compose up --build -d
curl http://127.0.0.1:24721/healthz
docker compose down
```

服务把接收记录写入 `dispatch-data` 数据卷。镜像构建只复制应用源码，运行期不需要访问包仓库。
