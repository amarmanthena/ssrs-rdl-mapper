"""Turn report, dataset and column names into plain words.

A glossary is a CSV file with three columns, `term,plain,kind`:

- `word`: one word or abbreviation, or a phrase of up to three words (`cust` -> `customer`, `rgn nm` ->
  `region name`). Matched on whole words after a name is split at underscores, spaces and capital letters.
- `name`: a whole report, dataset, procedure or column name (`rpt_SlsByRgn` -> `sales by region`). Wins over
  everything else.
- `prefix`: a leading word to drop, such as `rpt`, `ds` or `usp`, when more words follow.
- `suffix`: a trailing word that marks a copy or a version, such as `old`; it moves into brackets at the end.

The default glossary sits in reference/glossary.csv. Files passed with --glossary are read after it, so a team's
own terms win. An empty `plain` drops the word. The splitting and matching are plain rules, so the same names
always give the same words.

Standard library only.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[1] / "reference" / "glossary.csv"
KINDS = ("word", "name", "prefix", "suffix")
TOKEN = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
SMALL = {"and", "or", "by", "of", "for", "to", "from", "in", "on", "per", "the", "a", "an", "with", "vs"}


class GlossaryError(Exception):
    """A glossary file that can't be read."""


def split_words(name: str) -> list[str]:
    """CustomerOrders -> [Customer, Orders]; rpt_SlsByRgn -> [rpt, Sls, By, Rgn]; SKUList -> [SKU, List]."""
    out = []
    for part in re.split(r"[\s_\-./\\]+", name or ""):
        out += TOKEN.findall(part)
    return out


class Glossary:
    def __init__(self) -> None:
        self.words: dict[tuple[str, ...], tuple[str, str]] = {}
        self.names: dict[str, tuple[str, str]] = {}
        self.prefixes: dict[str, tuple[str, str]] = {}
        self.suffixes: dict[str, tuple[str, str]] = {}
        self.sources: list[str] = []
        self.size = 0

    @classmethod
    def load(cls, paths: list[Path] | None = None, default: bool = True) -> "Glossary":
        g = cls()
        if default:
            g.read(DEFAULT, "default glossary")
        for p in paths or []:
            g.read(Path(p), Path(p).name)
        return g

    def read(self, path: Path, label: str) -> None:
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise GlossaryError(f"can't read glossary {path}: {exc}") from exc
        reader = csv.DictReader(text.splitlines())
        cols = {c.strip().lower() for c in (reader.fieldnames or [])}
        if not {"term", "plain"} <= cols:
            raise GlossaryError(f"{Path(path).name}: a glossary needs 'term' and 'plain' columns")
        self.sources.append(label)
        for row in reader:
            low = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
            term, plain, kind = low.get("term", ""), low.get("plain", ""), (low.get("kind") or "word").lower()
            if not term:
                continue
            if kind not in KINDS:
                raise GlossaryError(f"{Path(path).name}: kind must be one of {', '.join(KINDS)}, got {kind!r}")
            self.add(term, plain, kind, label)

    def add(self, term: str, plain: str, kind: str = "word", source: str = "glossary") -> None:
        self.size += 1
        if kind == "name":
            self.names[_name_key(term)] = (plain, source)
        elif kind == "prefix":
            self.prefixes[term.lower()] = (plain, source)
        elif kind == "suffix":
            self.suffixes[term.lower()] = (plain, source)
        else:
            words = tuple(w.lower() for w in split_words(term)) or (term.lower(),)
            self.words[words] = (plain, source)

    # ------------------------------------------------------------------ naming

    def plain(self, name: str, used: list | None = None) -> str:
        """Plain words for a name, lower case apart from acronyms. `used` collects the glossary entries applied."""
        used = used if used is not None else []
        raw = (name or "").strip()
        if not raw:
            return ""
        last = raw.rsplit(".", 1)[-1] if re.fullmatch(r"[\w\[\]]+\.[\w\[\]]+", raw) else raw
        for candidate in (raw, last):
            hit = self.names.get(_name_key(candidate))
            if hit:
                used.append({"term": candidate, "plain": hit[0], "kind": "name", "source": hit[1]})
                return hit[0]
        tokens = split_words(last)
        if not tokens:
            return raw
        while len(tokens) > 1 and tokens[0].lower() in self.prefixes:
            t = tokens.pop(0)
            plain, src = self.prefixes[t.lower()]
            used.append({"term": t, "plain": plain, "kind": "prefix", "source": src})
            if plain:
                tokens.insert(0, plain)
                break
        tail = []
        while len(tokens) > 1:
            t = tokens[-1]
            if t.lower() in self.suffixes:
                plain, src = self.suffixes[t.lower()]
                used.append({"term": t, "plain": plain, "kind": "suffix", "source": src})
                tail.insert(0, plain or t.lower())
                tokens.pop()
            elif re.fullmatch(r"(19|20)\d\d", t):
                tail.insert(0, t)
                tokens.pop()
            else:
                break
        words, i = [], 0
        while i < len(tokens):
            for n in (3, 2, 1):
                key = tuple(t.lower() for t in tokens[i:i + n])
                if len(key) == n and key in self.words:
                    plain, src = self.words[key]
                    used.append({"term": " ".join(tokens[i:i + n]), "plain": plain, "kind": "word", "source": src})
                    if plain:
                        words.append(plain)
                    i += n
                    break
            else:
                t = tokens[i]
                words.append(t if t.isupper() and len(t) > 1 or t.isdigit() else t.lower())
                i += 1
        text = " ".join(words)
        if tail:
            text += f" ({', '.join(tail)})"
        return re.sub(r"\s+", " ", text).strip() or raw

    def title(self, name: str, used: list | None = None) -> str:
        """Sentence case: CustomerOrders -> Customer orders."""
        return sentence_case(self.plain(name, used))

    def base(self, name: str, used: list | None = None) -> str:
        """The thing a column names, without ID, key, code or name: CustomerID and CustomerName -> customer."""
        text = self.plain(name, used)
        stripped = re.sub(r"\s+(ID|IDs|id|key|code|name|number|no)$", "", text)
        return stripped if stripped and stripped != text else text


def sentence_case(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _name_key(name: str) -> str:
    return re.sub(r"[\s_\-\[\]]", "", name or "").lower()
