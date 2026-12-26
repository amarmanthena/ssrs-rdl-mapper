#!/usr/bin/env python3
"""Write the "after" side of an invented pull request against examples/reports.

The change is the kind a report developer makes in a normal week, with one fix and two mistakes in it:

- OrderLines: the srShipments subreport now passes IncludeReturns, which fixes the broken subreport.
- CustomerOrders: dsCustomers also returns each customer's email from a new contacts table.
- CustomerProfile: a new required AsOfDate parameter, which the drillthrough from CustomerOrders doesn't pass.

    python examples/pr-review/make_sample_pr.py OUT_DIR
    python skills/ssrs-pr-review/scripts/pr_review.py --base examples/reports --head OUT_DIR \\
        --path-prefix examples/reports/ --out examples/pr-review/output
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

REPORTS = Path(__file__).resolve().parents[1] / "reports"

EDITS = {
    "OrderLines.rdl": [(
        '                        <Parameter Name="LineNumber"><Value>=Fields!LineNumber.Value</Value></Parameter>\n',
        '                        <Parameter Name="LineNumber"><Value>=Fields!LineNumber.Value</Value></Parameter>\n'
        '                        <Parameter Name="IncludeReturns"><Value>false</Value></Parameter>\n',
    )],
    "CustomerOrders.rdl": [
        ("<CommandText>SELECT c.CustomerID, c.CustomerName, c.Region, COUNT(o.OrderID) AS OrderCount\n"
         "FROM dbo.Customers AS c\n"
         "JOIN dbo.Orders AS o ON o.CustomerID = c.CustomerID\n",
         "<CommandText>SELECT c.CustomerID, c.CustomerName, c.Region, cc.Email, COUNT(o.OrderID) AS OrderCount\n"
         "FROM dbo.Customers AS c\n"
         "JOIN dbo.Orders AS o ON o.CustomerID = c.CustomerID\n"
         "LEFT JOIN dbo.CustomerContacts AS cc ON cc.CustomerID = c.CustomerID\n"),
        ("GROUP BY c.CustomerID, c.CustomerName, c.Region</CommandText>",
         "GROUP BY c.CustomerID, c.CustomerName, c.Region, cc.Email</CommandText>"),
        ('        <Field Name="Region"><DataField>Region</DataField><rd:TypeName>System.String</rd:TypeName></Field>\n',
         '        <Field Name="Region"><DataField>Region</DataField><rd:TypeName>System.String</rd:TypeName></Field>\n'
         '        <Field Name="Email"><DataField>Email</DataField><rd:TypeName>System.String</rd:TypeName></Field>\n'),
    ],
    "CustomerProfile.rdl": [(
        "      <Prompt>Customer</Prompt>\n    </ReportParameter>\n",
        "      <Prompt>Customer</Prompt>\n    </ReportParameter>\n"
        "    <ReportParameter Name=\"AsOfDate\">\n      <DataType>DateTime</DataType>\n"
        "      <Prompt>As of</Prompt>\n    </ReportParameter>\n",
    )],
}


def make(out: Path) -> Path:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(REPORTS, out)
    for name, edits in EDITS.items():
        path = out / name
        text = path.read_text(encoding="utf-8")
        for old, new in edits:
            if old not in text:
                raise SystemExit(f"{name}: the sample report changed, so this edit no longer applies: {old[:60]!r}")
            text = text.replace(old, new, 1)
        path.write_text(text, encoding="utf-8")
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(make(Path(sys.argv[1])))
