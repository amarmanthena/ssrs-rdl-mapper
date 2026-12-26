# SSRS expressions to DAX, Tableau and LookML

The converter drafts DAX for calculated fields. Check every draft: SSRS expressions run
per row or per group in a report, DAX measures run in filter context, and the same text
can mean different things.

| SSRS | DAX | Tableau | LookML / SQL |
| --- | --- | --- | --- |
| `=Fields!Amount.Value` | `Table[Amount]` | `[Amount]` | `${TABLE}.Amount` |
| `=Sum(Fields!Amount.Value)` | `SUM(Table[Amount])` as a measure | `SUM([Amount])` | measure `type: sum` |
| `=CountRows()` | `COUNTROWS(Table)` | `COUNT([Number of Records])` | measure `type: count` |
| `=Avg(Fields!Price.Value)` | `AVERAGE(Table[Price])` | `AVG([Price])` | measure `type: average` |
| `=IIf(a, b, c)` | `IF(a, b, c)` | `IF a THEN b ELSE c END` | `CASE WHEN a THEN b ELSE c END` |
| `=IsNothing(Fields!X.Value)` | `ISBLANK(Table[X])` | `ISNULL([X])` | `X IS NULL` |
| `=Parameters!Region.Value` | slicer value, `SELECTEDVALUE(...)` | `[Parameters].[Region]` | `{% parameter region %}` |
| `=Today()` / `=Now()` | `TODAY()` / `NOW()` | `TODAY()` / `NOW()` | `CURRENT_DATE` |
| `=DateAdd("m", -3, Today())` | `EDATE(TODAY(), -3)` | `DATEADD('month', -3, TODAY())` | `DATEADD(month, -3, CURRENT_DATE)` |
| `=Format(Fields!Amt.Value, "C2")` | format string on the measure | number format on the field | `value_format_name: usd` |
| `=Fields!A.Value & " " & Fields!B.Value` | `Table[A] & " " & Table[B]` | `[A] + " " + [B]` | `CONCAT(A, ' ', B)` |
| `=RunningValue(...)` | DAX window functions or `CALCULATE` with filter | table calculation `RUNNING_SUM` | window function in derived table |
| `=Code.MyFunction(...)` | rewrite by hand | rewrite by hand | rewrite by hand |
| `=Globals!PageNumber`, `User!UserID` | paginated only / `USERPRINCIPALNAME()` for RLS | paginated only / `USERNAME()` | paginated only / user attribute |

Scope is the trap: `Sum(Fields!Amount.Value, "GroupName")` aggregates a report group.
In DAX that is usually the visual's own grouping, or `CALCULATE(SUM(...), ALLEXCEPT(...))`
when the total must ignore one filter. In Tableau it is a FIXED level-of-detail
expression. Name the scope in the validation cases.
