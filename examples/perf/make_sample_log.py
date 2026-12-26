#!/usr/bin/env python3
"""Write examples/perf/execution-log.csv (or the path given): an invented ExecutionLog3 export for the sample reports.

Every value here is made up. The shape follows the ReportServer ExecutionLog3 view: one row per request,
the three timing columns in milliseconds, and the AdditionalInfo XML with a <DataSet> entry per query run.
The numbers are built so the sample tells a story worth tracing:

- CustomerOrders repeats the OrderLines subreport once per customer, so dsOrderLines runs dozens of times
  per execution (the classic subreport N+1).
- PDF and Excel rendering cost far more than the web viewer.
- The first request each morning waits a few seconds before SSRS starts on it (a cold report server).
- LineShipments never runs, because OrderLines doesn't pass its required IncludeReturns parameter.
- The RegionList shared dataset logs its own rows, mostly served from cache.

The script is deterministic: the same seed writes the same file.
"""
import csv
import random
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

SEED = 20261226
OUT = Path(__file__).resolve().parent / "execution-log.csv"
COLUMNS = ["InstanceName", "ItemPath", "UserName", "ExecutionId", "RequestType", "Format", "Parameters",
           "ItemAction", "TimeStart", "TimeEnd", "TimeDataRetrieval", "TimeProcessing", "TimeRendering",
           "Source", "Status", "ByteCount", "RowCount", "AdditionalInfo"]
REGIONS = {"WEST": 30, "EAST": 24, "CENT": 16, "SOUTH": 11}
USERS = [f"EXAMPLE\\analyst{n:02d}" for n in range(1, 13)]


def ts(t: datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M:%S.") + f"{t.microsecond // 1000:03d}"


def info(connections, scal_proc=0, scal_page=0, mem_proc=0, mem_page=0) -> str:
    parts = ["<AdditionalInfo><ProcessingEngine>2</ProcessingEngine>",
             f"<ScalabilityTime><Pagination>{scal_page}</Pagination><Processing>{scal_proc}</Processing></ScalabilityTime>",
             f"<EstimatedMemoryUsageKB><Pagination>{mem_page}</Pagination><Processing>{mem_proc}</Processing>"
             "</EstimatedMemoryUsageKB>"]
    if connections:
        parts.append("<DataExtension><SQL>%d</SQL></DataExtension><Connections>" % len(connections))
        for open_ms, datasets in connections:
            parts.append(f"<Connection><ConnectionOpenTime>{open_ms}</ConnectionOpenTime>"
                         "<DataSource><Name>SalesDW</Name><DataExtension>SQL</DataExtension></DataSource><DataSets>")
            for name, rows, total in datasets:
                parts.append(f"<DataSet><Name>{escape(name)}</Name><RowsRead>{rows}</RowsRead>"
                             f"<TotalTimeDataRetrieval>{total}</TotalTimeDataRetrieval>"
                             f"<ExecuteReaderTime>{max(1, int(total * 0.8))}</ExecuteReaderTime></DataSet>")
            parts.append("</DataSets></Connection>")
        parts.append("</Connections>")
    parts.append("</AdditionalInfo>")
    return "".join(parts)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    out = Path(args[0]) if args else OUT
    rng = random.Random(SEED)
    rows = []
    first_of_day = set()

    def new_id():
        return str(uuid.UUID(int=rng.getrandbits(128), version=4))

    def warmup(day, t):
        if day in first_of_day:
            return rng.randint(12, 70)
        first_of_day.add(day)
        return rng.randint(2100, 3400)

    def add(**kw):
        row = {c: "" for c in COLUMNS}
        row.update(kw)
        rows.append(row)

    def customer_orders(t, request_type, fmt, region, start_date, user):
        day = t.date()
        exec_id = new_id()
        wait = warmup(day, t)
        customers = max(4, int(rng.gauss(REGIONS[region], REGIONS[region] * 0.18)))
        if start_date == "2026-06-01":
            customers = int(customers * 2.6)
        open_main = rng.randint(3, 25)
        ds_customers = int(110 + customers * 4.2 + rng.gauss(0, 25))
        connections = [(open_main, [("dsCustomers", customers, ds_customers)])]
        lines_total, sub_ms, sub_runs = 0, 0, []
        aborted = request_type == "Interactive" and rng.random() < 0.02
        runs = customers if not aborted else customers // 2
        for _ in range(runs):
            lines = rng.randint(3, 40)
            ms = int(16 + lines * 1.7 + abs(rng.gauss(0, 6)))
            if rng.random() < 0.006:
                ms = rng.randint(520, 760)
            sub_runs.append(("dsOrderLines", lines, ms))
            lines_total += lines
            sub_ms += ms
        sub_open = rng.randint(1, 6)
        if sub_runs:
            connections.append((sub_open, sub_runs))
            sub_ms += sub_open
        data = open_main + ds_customers + sub_ms
        processing = int(170 + customers * 6.5 + rng.gauss(0, 30))
        scal_proc = rng.randint(180, 520) if customers > 60 else 0
        processing += scal_proc
        if fmt == "RPL":
            rendering, size = int(85 + customers * 2.1 + abs(rng.gauss(0, 20))), 40_000 + customers * 1_200
        elif fmt == "PDF":
            rendering, size = int(620 + customers * 31 + abs(rng.gauss(0, 120))), 90_000 + customers * 6_100
        else:
            rendering, size = int(380 + customers * 14 + abs(rng.gauss(0, 60))), 30_000 + customers * 2_900
        scal_page = rng.randint(90, 300) if fmt == "PDF" and customers > 60 else 0
        rendering += scal_page
        status = "rsSuccess"
        if aborted:
            status, rendering, size = "rsProcessingAborted", 0, 0
        elif fmt == "EXCELOPENXML" and rng.random() < 0.05:
            status, size = "rsRenderingExtensionError", 0
        total = wait + data + processing + rendering
        params = f"Region={region}&StartDate={start_date}"
        add(InstanceName=rng.choice(["RS01", "RS02"]), ItemPath="/Sales/CustomerOrders", UserName=user,
            ExecutionId=exec_id, RequestType=request_type, Format=fmt, Parameters=params, ItemAction="Render",
            TimeStart=ts(t), TimeEnd=ts(t + timedelta(milliseconds=total)), TimeDataRetrieval=data,
            TimeProcessing=processing, TimeRendering=rendering, Source="Live", Status=status, ByteCount=size,
            RowCount=customers + lines_total,
            AdditionalInfo=info(connections, scal_proc, scal_page, customers * 40, customers * 25 if fmt == "PDF" else 6))
        # The Region parameter's valid values come from the RegionList shared dataset, logged as its own row.
        cached = rng.random() < 0.85
        shared_ms = 0 if cached else rng.randint(38, 95)
        st = t + timedelta(milliseconds=wait + 2)
        add(InstanceName=rows[-1]["InstanceName"], ItemPath="/Shared Datasets/RegionList", UserName=user,
            ExecutionId=exec_id, RequestType=request_type, Format="", Parameters="", ItemAction="Execute",
            TimeStart=ts(st), TimeEnd=ts(st + timedelta(milliseconds=shared_ms + 3)), TimeDataRetrieval=shared_ms,
            TimeProcessing=1, TimeRendering=0, Source="Cache" if cached else "Live", Status="rsSuccess",
            ByteCount=0, RowCount=4, AdditionalInfo=info([] if cached else [(rng.randint(2, 9), [("RegionList", 4, shared_ms)])]))
        end = t + timedelta(milliseconds=total)
        if fmt == "RPL" and status == "rsSuccess":
            for page in range(rng.choice([0, 0, 0, 1, 1, 2, 3])):
                end += timedelta(seconds=rng.randint(6, 50))
                pr, pp = rng.randint(70, 210), rng.randint(4, 18)
                add(InstanceName=rows[-1]["InstanceName"], ItemPath="/Sales/CustomerOrders", UserName=user,
                    ExecutionId=exec_id, RequestType=request_type, Format="RPL", Parameters=params,
                    ItemAction="Render", TimeStart=ts(end), TimeEnd=ts(end + timedelta(milliseconds=pr + pp + 3)),
                    TimeDataRetrieval=0, TimeProcessing=pp, TimeRendering=pr, Source="Session", Status="rsSuccess",
                    ByteCount=30_000 + rng.randint(0, 20_000), RowCount=0, AdditionalInfo=info([]))
            if rng.random() < 0.35:
                end += timedelta(seconds=rng.randint(8, 70))
                customer_profile(end, user)

    def customer_profile(t, user):
        ms = rng.randint(80, 420)
        open_ms = rng.randint(2, 20)
        processing, rendering = rng.randint(35, 95), rng.randint(55, 160)
        wait = rng.randint(10, 60)
        total = wait + open_ms + ms + processing + rendering
        add(InstanceName=rng.choice(["RS01", "RS02"]), ItemPath="/Sales/CustomerProfile", UserName=user,
            ExecutionId=new_id(), RequestType="Interactive", Format="RPL",
            Parameters=f"CustomerID={rng.randint(10001, 10400)}", ItemAction="Render", TimeStart=ts(t),
            TimeEnd=ts(t + timedelta(milliseconds=total)), TimeDataRetrieval=open_ms + ms,
            TimeProcessing=processing, TimeRendering=rendering, Source="Live", Status="rsSuccess",
            ByteCount=rng.randint(18_000, 26_000), RowCount=1,
            AdditionalInfo=info([(open_ms, [("dsProfile", 1, ms)])], mem_proc=4))

    for d in range(5):  # Monday 14 to Friday 18 December 2026
        day = datetime(2026, 12, 14) + timedelta(days=d)
        for i, region in enumerate(REGIONS):  # 06:00 subscriptions: one PDF per region
            t = day + timedelta(hours=6, seconds=i * 40 + rng.randint(0, 9), milliseconds=rng.randint(0, 999))
            customer_orders(t, "Subscription", "PDF", region, "2026-12-01", "EXAMPLE\\ssrs-subscriptions")
        t = day + timedelta(hours=8, minutes=rng.randint(0, 20))
        while t < day + timedelta(hours=17, minutes=30):
            fmt = rng.choices(["RPL", "PDF", "EXCELOPENXML"], weights=[70, 18, 12])[0]
            region = rng.choice(list(REGIONS))
            start = rng.choices(["2026-12-01", "2026-11-01", "2026-06-01"], weights=[60, 34, 6])[0]
            customer_orders(t, "Interactive", fmt, region, start, rng.choice(USERS))
            t += timedelta(minutes=rng.randint(22, 58), seconds=rng.randint(0, 59), milliseconds=rng.randint(0, 999))

    rows.sort(key=lambda r: r["TimeStart"])
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} rows to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
