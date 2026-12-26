"""导出所选报表版本。禁止将名称识别为链接或公式。"""

import csv
from io import BytesIO, StringIO

from xlsxwriter import Workbook

from .report_metrics import LABELS, overview_text, submission_counts, submission_table


def attempt_rows(data):
    a = data["attempts"]
    if not a or not a["covered"]:
        return []
    return [["有尝试历史", "首次成功率", "重试次数", "重试后成功"],
            [a["covered"], f'{a["first_rate"]:.1f}%', a["retries"], a["recovered"]]]


def excel(kind, start, end, data, source="实时"):
    stream = BytesIO()
    with Workbook(
        stream, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    ) as book:
        title = book.add_format({"bg_color": "#174673", "font_color": "white", "bold": True, "font_size": 14})
        header = book.add_format({"bg_color": "#DCECF8", "font_color": "#174673", "bold": True})
        partners_n, journals_n = submission_counts(data)

        def sheet(label, columns, widths):
            ws = book.add_worksheet(label)
            ws.merge_range(
                0, 0, 0, len(columns) - 1, f"{LABELS[kind]} · {start} 至 {end} · {source}版", title
            )
            ws.set_row(0, 28)
            ws.write_row(1, 0, columns, header)
            for i, width in enumerate(widths):
                ws.set_column(i, i, width)
            ws.freeze_panes(2, 1)
            return ws

        summary = sheet("汇总", ["有效投稿", "合作代理", "期刊数量", "未填代理"], [18] * 4)
        summary.write_row(2, 0, [data["success"], partners_n, journals_n, data["unassigned"]])
        last = data["previous_end"]
        summary.merge_range("A5:D5", f"上期 {data['previous']} 至 {last}，仅统计通过校验并成功入库的投稿。")
        summary.merge_range("A6:D6", "山西文苑新章文化传媒有限公司 · 期刊数据分析系统", header)
        for i, line in enumerate(overview_text(data, start, end), 6):
            summary.merge_range(i, 0, i, 3, line, book.add_format({"text_wrap": True}))
            summary.set_row(i, 16 * (1 + len(line) // 38))
        if attempt_rows(data):
            labels, values = attempt_rows(data)
            sheet("生成稳定性", labels, [20] * 4).write_row(2, 0, values)
        partners = sheet(
            "合作代理", ["合作代理", "本期投稿", "上期投稿", "增减", "有投稿天数", "等级", "变化"],
            [42, 14, 14, 14, 14, 14, 20],
        )
        for i, p in enumerate(data["partners"], 3):
            partners.write_row(i - 1, 0, [p["name"], p["calls"], p["prev"]])
            partners.write_formula(f"D{i}", f"=B{i}-C{i}", None, p["delta"])
            partners.write_row(i - 1, 4, [p["active"], p["tier"], p["state"]])
        if data["partners"]:
            partners.autofilter(1, 0, len(data["partners"]) + 1, 6)
        daily = sheet("每日投稿", ["工作日期", "有效投稿"], [22, 16])
        for i, point in enumerate(data["daily"], 2):
            n = point["count"]
            daily.write_row(i, 0, [point["date"], n])
        templates = sheet("期刊统计", ["所属期刊", "有效投稿"], [40, 16])
        for i, t in enumerate(data["templates"], 2):
            templates.write_row(
                i, 0, [t["name"] or "未填期刊", t["calls"]]
            )
        if data["months"]:
            months = sheet("近12个月", ["月份", "有效投稿"], [24, 24])
            for i, point in enumerate(data["months"], 2):
                months.write_row(i, 0, [point["date"], point["success"]])
        table = submission_table(data)
        names = [t for t, _ in table["columns"]]
        for offset in range(0, max(len(names), 1), 100):
            block = names[offset : offset + 100]
            tab = "代理与期刊" + (str(1 + offset // 100) if offset else "")
            cross = sheet(
                tab,
                ["合作代理", table["label"], *[t or "未填期刊" for t in block]],
                [34, 18] + [24] * len(block),
            )
            for i, (name, count) in enumerate(table["rows"], 2):
                row = table["cells"][name]
                cross.write_row(i, 0, [name or "未填合作代理", count, *[row.get(t, 0) for t in block]])
    stream.seek(0)
    return stream


def csv_report(kind, start, end, data, source):
    from ..routes.records_csv import _csv_safe

    text = StringIO()
    writer = csv.writer(text, lineterminator="\r\n")
    writer.writerow([LABELS[kind], str(start), str(end), source + "版"])
    writer.writerow(["有效投稿", "合作代理", "期刊数量", "未填代理"])
    writer.writerow([data["success"], *submission_counts(data), data["unassigned"]])
    stability = attempt_rows(data)
    if stability:
        labels, values = stability
        writer.writerow(labels)
        writer.writerow(values)
    writer.writerow(["合作代理", "本期投稿", "上期投稿", "增减"])
    for p in data["partners"]:
        writer.writerow([_csv_safe(p["name"]), p["calls"], p["prev"], p["delta"]])
    if data["templates"]:
        writer.writerow(["所属期刊", "本期投稿"])
        for t in data["templates"]:
            writer.writerow([_csv_safe(t["name"] or "未填期刊"), t["calls"]])
    if data["matrix"]:
        table = submission_table(data)
        writer.writerow(["合作代理", "所属期刊", table["label"]])
        for name, _ in table["rows"]:
            for title, count in sorted(table["cells"][name].items()):
                writer.writerow([_csv_safe(name or "未填合作代理"), _csv_safe(title or "未填期刊"), count])
    return BytesIO(text.getvalue().encode("utf-8-sig"))
