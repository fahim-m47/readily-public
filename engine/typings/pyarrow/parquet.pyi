from pathlib import Path

from .compute import Expression

class Table:
    def to_pylist[Row](self) -> list[Row]: ...

def read_table(source: Path, *, filters: Expression) -> Table: ...
