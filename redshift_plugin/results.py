"""Lossless JSON values and bounded result materialization."""

import base64
import datetime
import decimal
import json
import math
import re
from dataclasses import dataclass, field


def value(item):
    if item is None or isinstance(item, (str, bool)):
        return item
    if isinstance(item, int):
        return str(item) if abs(item) > 9007199254740991 else item
    if isinstance(item, decimal.Decimal):
        return str(item)
    if isinstance(item, float):
        return item if math.isfinite(item) else str(item)
    if isinstance(item, (datetime.datetime, datetime.date, datetime.time)):
        return item.isoformat()
    if isinstance(item, (bytes, bytearray, memoryview)):
        return "base64:" + base64.b64encode(item).decode("ascii")
    if isinstance(item, (dict, list, tuple)):
        return json.dumps(item, default=value, ensure_ascii=False)
    return str(item)


def api_value(cell, column_type=""):
    if cell.get("isNull"):
        return None
    kind = column_type.lower()
    if "stringValue" in cell and kind in ("varbyte", "varbinary", "binary varying", "geometry"):
        try:
            raw = base64.b64decode(cell["stringValue"], validate=True)
        except ValueError:
            raise ValueError("Invalid base64 binary result from Redshift Data API") from None
        # Data API strings wrap Redshift's hexadecimal geometry representation in base64.
        if kind == "geometry" and re.fullmatch(rb"(?:[0-9a-fA-F]{2})+", raw):
            return raw.decode("ascii")
        return value(raw)
    for key in ("stringValue", "longValue", "doubleValue", "booleanValue", "blobValue"):
        if key in cell:
            return value(cell[key])
    raise ValueError("Invalid Data API field")


@dataclass
class Result:
    columns: list = field(default_factory=list)
    types: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    affected: int = 0
    truncated: bool = False
    size: int = 0

    def add(self, row, config, *, limits=None):
        converted = [value(cell) for cell in row]
        size = len(json.dumps(converted, ensure_ascii=False).encode())
        max_rows, max_bytes = limits if limits is not None else (config.get("max_rows"), config.get("max_bytes"))
        if len(self.rows) >= max_rows or self.size + size > max_bytes:
            self.truncated = True
            return False
        self.rows.append(converted)
        self.size += size
        return True

    def page(self, page, limit):
        start = (page - 1) * limit
        return dict(columns=self.columns, rows=self.rows[start:start + limit],
                    affected_rows=max(0, self.affected), truncated=self.truncated,
                    column_types=self.types,
                    pagination=dict(page=page, page_size=limit, total_rows=len(self.rows),
                                    has_more=start + limit < len(self.rows)))
