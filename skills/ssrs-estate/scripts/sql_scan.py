"""A small, forgiving reader for the T-SQL found in SSRS datasets and report procedures.

It is not a SQL parser. It finds the tables a query reads, the alias each one goes by, every column
reference with the clause it sits in (select, join, filter, group, order), and what each output column
of the final SELECT is made from. That is enough for column lineage and for a handful of tuning checks.
Anything it can't place is listed as unresolved rather than guessed.

Standard library only.
"""
from __future__ import annotations

import re

KEYWORDS = {
    "select", "from", "where", "join", "inner", "left", "right", "full", "outer", "cross", "apply", "on",
    "and", "or", "not", "in", "is", "null", "as", "by", "group", "order", "having", "distinct", "top",
    "case", "when", "then", "else", "end", "between", "like", "exists", "union", "all", "with", "nolock",
    "asc", "desc", "over", "partition", "into", "values", "set", "update", "insert", "delete", "declare",
    "begin", "if", "return", "option", "recompile", "percent", "ties", "offset", "fetch", "next", "rows",
    "only", "row", "first", "nocount", "exec", "execute", "procedure", "proc", "create", "alter", "table",
    "cast", "convert", "int", "date", "datetime", "datetime2", "varchar", "nvarchar", "char", "nchar",
    "bit", "decimal", "numeric", "money", "float", "bigint", "smallint", "tinyint", "time", "readuncommitted",
    "true", "false", "current_timestamp", "escape", "collate", "pivot", "unpivot", "for", "xml", "path",
    "intersect", "except", "within", "returns", "go", "max", "output",
}
CLAUSES = ("select", "from", "where", "group by", "having", "order by", "option")
ROLE = {"select": "select", "where": "filter", "having": "filter", "group by": "group", "order by": "order",
        "on": "join"}
AGGREGATES = {"count", "sum", "avg", "min", "max", "count_big", "stdev", "var", "string_agg"}
STATEMENT_START = re.compile(r"\b(select|insert|update|delete|merge|set|if|while|return|declare|exec|execute|"
                             r"begin|end|with)\b", re.I)


def strip_comments(sql: str) -> str:
    """Remove -- and /* */ comments, keeping string literals intact."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'" and j + 1 < n and sql[j + 1] == "'":
                    j += 2
                    continue
                if sql[j] == "'":
                    break
                j += 1
            out.append(sql[i:j + 1])
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            out.append(" ")
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _mask_strings(sql: str) -> str:
    """Replace string literal contents with x so identifiers inside quotes are never read."""
    return re.sub(r"'(?:[^']|'')*'", lambda m: "'" + "x" * (len(m.group(0)) - 2) + "'", sql)


def normalize(sql: str) -> str:
    """Comments out, [brackets] and "quotes" around names removed, strings masked."""
    s = strip_comments(sql or "")
    s = re.sub(r"\[([^\]]+)\]", lambda m: m.group(1).replace(" ", "_"), s)
    s = re.sub(r'"(\w+)"', r"\1", s)
    return _mask_strings(s)


def _depths(s: str) -> list[int]:
    depth, out = 0, []
    for ch in s:
        if ch == "(":
            depth += 1
            out.append(depth)
        elif ch == ")":
            out.append(depth)
            depth = max(0, depth - 1)
        else:
            out.append(depth)
    return out


def _top_level(s: str, pattern: str) -> list[re.Match]:
    d = _depths(s)
    return [m for m in re.finditer(pattern, s, re.I) if d[m.start()] == 0]


def split_top(s: str, sep: str = ",") -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def clauses(select_sql: str) -> dict:
    """Split one SELECT statement into its top-level clauses."""
    s = select_sql
    marks = []
    for name in CLAUSES:
        pat = r"\b" + name.replace(" ", r"\s+") + r"\b"
        for m in _top_level(s, pat):
            marks.append((m.start(), m.end(), name))
            if name != "select":
                break
        if name == "select" and marks:
            marks = [marks[0]]
    marks.sort()
    out = {}
    for i, (start, end, name) in enumerate(marks):
        stop = marks[i + 1][0] if i + 1 < len(marks) else len(s)
        out.setdefault(name, s[end:stop].strip())
    return out


def select_statements(sql: str) -> list[str]:
    """The top-level SELECT statements in a batch or procedure body. A CTE head is dropped, its SELECT kept."""
    s = normalize(sql)
    s = re.sub(r"(?is)^\s*create\s+(or\s+alter\s+)?proc(edure)?\b.*?\bas\b", " ", s, count=1)
    d = _depths(s)
    starts, case_depth = [], 0
    for m in re.finditer(r"\b(case|end|select|insert|update|delete|merge|set|if|while|return|declare|exec|"
                         r"execute|begin|with)\b", s, re.I):
        word = m.group(1).lower()
        if d[m.start()] != 0:
            continue
        if word == "case":
            case_depth += 1
            continue
        if word == "end" and case_depth:
            case_depth -= 1
            continue
        if word == "with" and re.match(r"\s*\(", s[m.end():]):
            continue  # a table hint such as WITH (NOLOCK)
        if word == "set" and starts and starts[-1][1] == "update":
            continue
        starts.append((m.start(), word, m.end()))
    stmts = []
    for i, (pos, word, after) in enumerate(starts):
        if word not in ("select", "with"):
            continue
        if word == "select" and i and starts[i - 1][1] == "with":
            continue  # already taken as part of the WITH statement
        if word == "select" and i and starts[i - 1][1] == "insert":
            continue  # INSERT ... SELECT feeds a table, it returns no rows
        if word == "select" and i and _is_set_operation(s[starts[i - 1][2]:pos]):
            continue  # the second half of a UNION, kept with the first
        stop = len(s)
        for later_pos, later_word, _ in starts[i + 1:]:
            if word == "with" and later_word == "select" and not stmts_has_select(s[pos:later_pos]):
                continue
            if later_word in ("select", "with") and _is_set_operation(s[after:later_pos]):
                continue
            stop = later_pos
            break
        text = s[pos:stop].strip().rstrip(";").strip()
        if word == "with":
            sel = _top_level(text, r"\bselect\b")
            text = text[sel[0].start():] if sel else ""
        if text.lower().startswith("select"):
            stmts.append(text)
    return stmts


def stmts_has_select(text: str) -> bool:
    """True once a WITH statement has reached its own top-level SELECT."""
    return bool(_top_level(text, r"\bselect\b"))


def _is_set_operation(text: str) -> bool:
    return bool(re.search(r"\b(union(\s+all)?|intersect|except)\s*$", text.strip(), re.I))


def cte_names(sql: str) -> set[str]:
    s = normalize(sql)
    return {m.group(1).lower() for m in re.finditer(r"(?:\bwith|,)\s*(\w+)\s*(?:\([^)]*\))?\s+as\s*\(", s, re.I)}


TABLE_REF = re.compile(
    r"\b(from|join|apply)\s+(?!\()([#@]?[\w]+(?:\.[\w]+){0,3})(?:\s+(?:with\s*\([^)]*\)\s*)?(?:as\s+)?(?!(?:"
    + "|".join(sorted(KEYWORDS)) + r")\b)(\w+))?", re.I)


def tables_in(from_text: str) -> list[dict]:
    """Tables and aliases in a FROM clause, including joins and comma joins."""
    refs = []
    text = " from " + from_text
    depth = _depths(text)
    text = "".join(" join " if ch == "," and d == 0 else ch for ch, d in zip(text, depth))
    for m in TABLE_REF.finditer(text):
        name, alias = m.group(2), m.group(3)
        if name.lower() in KEYWORDS:
            continue
        refs.append({"name": name, "alias": alias})
    return refs


IDENT = re.compile(r"(?<![\w@#.])([A-Za-z_]\w*)(?:\.([A-Za-z_]\w*))?(?:\.([A-Za-z_]\w*))?(?![\w(])(?!\s*\()")


def column_refs(expr: str) -> list[tuple[str | None, str]]:
    """(qualifier, column) pairs in an expression; keywords, functions, variables and literals skipped."""
    out = []
    e = re.sub(r"'(?:[^']|'')*'", "''", expr)
    e = re.sub(r"\bas\s+\w+\s*$", "", e, flags=re.I)
    for m in IDENT.finditer(e):
        a, b, c = m.group(1), m.group(2), m.group(3)
        if c:
            qual, col = f"{a}.{b}", c
        elif b:
            qual, col = a, b
        else:
            qual, col = None, a
        if col.lower() in KEYWORDS and qual is None:
            continue
        if col == "*" or re.fullmatch(r"\d+", col):
            continue
        out.append((qual, col))
    return out


def _output_item(item: str) -> tuple[str | None, str]:
    """(output name, expression) for one select-list item."""
    m = re.match(r"^(\w+)\s*=\s*(?!=)(.+)$", item, re.S)
    if m and not re.match(r"^@", item):
        return m.group(1), m.group(2)
    m = re.match(r"^(.+?)\s+(?:as\s+)?(\w+)$", item, re.S | re.I)
    if m and m.group(2).lower() not in KEYWORDS and not m.group(1).rstrip().endswith("."):
        head = m.group(1).strip()
        if re.search(r"[\w)']$", head):
            return m.group(2), head
    m = re.match(r"^(?:\w+\.)*(\w+)$", item.strip())
    return (m.group(1) if m else None), item


def _subqueries(stmt: str) -> tuple[str, list[str]]:
    """Replace each outermost (SELECT ...) with (@@subN) and return the inner statements."""
    out, inner, i, n = [], [], 0, len(stmt)
    while i < n:
        m = re.match(r"\(\s*select\b", stmt[i:], re.I)
        if stmt[i] == "(" and m:
            depth, j = 1, i + 1
            while j < n and depth:
                depth += {"(": 1, ")": -1}.get(stmt[j], 0)
                j += 1
            out.append(f"(@@sub{len(inner)})")
            inner.append(stmt[i + 1:j - 1].strip())
            i = j
        else:
            out.append(stmt[i])
            i += 1
    return "".join(out), inner


def scan_select(stmt: str, ctes: set[str] | None = None, outer: dict | None = None) -> dict:
    """Tables, column references by role, and output columns of one SELECT statement."""
    ctes = ctes or set()
    stmt, nested = _subqueries(stmt)
    parts = clauses(stmt)
    from_text = parts.get("from", "")
    on_texts = [m.group(1) for m in re.finditer(r"\bon\b(.*?)(?=\b(?:inner|left|right|full|cross|join|outer)\b|$)",
                                              from_text, re.I | re.S)]
    tables = []
    for t in tables_in(from_text):
        if t["name"].startswith(("#", "@")) or t["name"].lower() in ctes:
            continue
        tables.append(t)
    alias = dict(outer or {})
    for t in tables:
        alias[t["name"].lower()] = t["name"]
        alias[t["name"].rsplit(".", 1)[-1].lower()] = t["name"]
        if t["alias"]:
            alias[t["alias"].lower()] = t["name"]
    derived = {t["alias"].lower() for t in tables_in(from_text) if t["alias"]} - set(alias)
    derived |= {m.group(1).lower() for m in re.finditer(r"\)\s*(?:as\s+)?(\w+)", from_text, re.I)}
    columns: dict[tuple, set] = {}
    unresolved = []

    def place(qual, col, role):
        if qual is None:
            if len(tables) == 1:
                target = tables[0]["name"]
            else:
                unresolved.append({"column": col, "role": role,
                                   "reason": "no table prefix and more than one table" if tables else "no table"})
                return None
        else:
            q = qual.lower()
            target = alias.get(q) or alias.get(q.rsplit(".", 1)[-1])
            if target is None:
                if q in derived or q in ctes:
                    return None
                unresolved.append({"column": f"{qual}.{col}", "role": role, "reason": f"unknown alias {qual}"})
                return None
        columns.setdefault((target, col), set()).add(role)
        return f"{target}.{col}"

    outputs = []
    star = False
    select_list = parts.get("select", "")
    select_list = re.sub(r"(?i)^\s*(distinct\s+)?(top\s*\(?\s*\d+\s*\)?\s*(percent\s+)?(with\s+ties\s+)?)?", "",
                         select_list)
    for item in split_top(select_list):
        if re.fullmatch(r"(?:\w+\.)?\*", item.strip()):
            star = True
            q = item.strip()[:-2] if "." in item else None
            outputs.append({"name": "*", "expression": item.strip(), "sources": [], "aggregate": False,
                            "table": alias.get(q.lower()) if q else (tables[0]["name"] if len(tables) == 1 else None)})
            continue
        if re.match(r"^\s*@\w+\s*=", item):
            continue
        name, expr = _output_item(item)
        sources = [s for q, c in column_refs(expr) if (s := place(q, c, "select"))]
        agg = bool(re.search(r"\b(" + "|".join(AGGREGATES) + r")\s*\(", expr, re.I))
        outputs.append({"name": name, "expression": expr.strip(), "sources": sorted(dict.fromkeys(sources)),
                        "aggregate": agg})
    for text in on_texts:
        for q, c in column_refs(text):
            place(q, c, "join")
    for clause in ("where", "having", "group by", "order by"):
        text = parts.get(clause, "")
        for q, c in column_refs(text):
            if clause == "order by" and q is None and any(o["name"] and o["name"].lower() == c.lower() for o in outputs):
                continue
            place(q, c, ROLE[clause])
    table_names = [t["name"] for t in tables]
    for n, sub in enumerate(nested):
        tag = f"@@sub{n}"
        in_select = tag in select_list
        in_filter = any(tag in parts.get(c, "") for c in ("where", "having")) or any(tag in t for t in on_texts)
        sub_sources = []
        for b in branches(sub):
            part = scan_select(b, ctes, alias)
            table_names += [t for t in part["tables"] if t not in table_names]
            for c in part["columns"]:
                roles = {"filter" if r == "select" and in_filter and not in_select else r for r in c["roles"]}
                columns.setdefault((c["table"], c["column"]), set()).update(roles)
            unresolved += part["unresolved"]
            sub_sources += [src for o in part["outputs"] for src in o["sources"]]
        if in_select:
            for o in outputs:
                if tag in o["expression"]:
                    o["sources"] = sorted(set(o["sources"]) | set(sub_sources))
                    o["expression"] = o["expression"].replace(tag, "SELECT ...")
    return {
        "tables": table_names,
        "columns": [{"table": t, "column": c, "roles": sorted(r)} for (t, c), r in sorted(columns.items())],
        "outputs": outputs,
        "star": star,
        "unresolved": unresolved,
        "clauses": parts,
    }


def cte_bodies(sql: str) -> list[str]:
    """The SELECT inside each WITH name AS ( ... ) block."""
    s = normalize(sql)
    out = []
    for m in re.finditer(r"(?:\bwith|,)\s*\w+\s*(?:\([^)]*\))?\s+as\s*\(", s, re.I):
        depth, i = 1, m.end()
        while i < len(s) and depth:
            depth += {"(": 1, ")": -1}.get(s[i], 0)
            i += 1
        body = s[m.end():i - 1].strip()
        if body.lower().startswith("select"):
            out.append(body)
    return out


def branches(stmt: str) -> list[str]:
    """A SELECT split at its top-level UNION, INTERSECT and EXCEPT."""
    marks = _top_level(stmt, r"\b(?:union(?:\s+all)?|intersect|except)\b")
    parts, last = [], 0
    for m in marks:
        parts.append(stmt[last:m.start()])
        last = m.end()
    parts.append(stmt[last:])
    return [p.strip() for p in parts if p.strip().lower().startswith("select")]


def scan(sql: str) -> dict:
    """Scan a query or procedure body. The last SELECT that returns rows gives the output columns."""
    ctes = cte_names(sql)
    stmts = select_statements(sql)
    tables, cols, unresolved, outputs, star = [], {}, [], [], False

    def take(part):
        for t in part["tables"]:
            if t not in tables:
                tables.append(t)
        for c in part["columns"]:
            cols.setdefault((c["table"], c["column"]), set()).update(c["roles"])
        unresolved.extend(part["unresolved"])

    for body in cte_bodies(sql):
        for b in branches(body):
            take(scan_select(b, ctes))
    for stmt in stmts:
        parts = [scan_select(b, ctes) for b in branches(stmt)]
        for part in parts:
            take(part)
        first = parts[0] if parts else None
        if first and not re.search(r"\binto\s+[#\w]", first["clauses"].get("select", ""), re.I) \
                and not all(o["name"] is None for o in first["outputs"]):
            outputs, star = first["outputs"], any(p["star"] for p in parts)
            if len(parts) > 1:
                for i, o in enumerate(outputs):
                    for other in parts[1:]:
                        if i < len(other["outputs"]):
                            o["sources"] = sorted(set(o["sources"]) | set(other["outputs"][i]["sources"]))
    return {
        "statements": len(stmts),
        "tables": tables,
        "columns": [{"table": t, "column": c, "roles": sorted(r)} for (t, c), r in sorted(cols.items())],
        "outputs": outputs,
        "star": star,
        "unresolved": unresolved,
    }


def procedure_name(sql: str) -> str | None:
    m = re.search(r"(?is)\bcreate\s+(?:or\s+alter\s+)?proc(?:edure)?\s+([\w.\[\]]+)", strip_comments(sql))
    return m.group(1).replace("[", "").replace("]", "") if m else None
