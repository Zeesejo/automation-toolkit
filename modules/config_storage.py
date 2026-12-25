"""Safely persist selected literal settings without regenerating config.py."""
import ast
import io
import os
import re
import shutil
import tempfile
import tokenize
from pathlib import Path
from typing import Any, Mapping


def _replace_assignments(source: str, updates: Mapping[str, Any], filename: str) -> str:
    tree = ast.parse(source, filename=filename)
    assignments = {}
    targets = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target, value = statement.targets[0], statement.value
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            target, value = statement.target, statement.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id in updates:
            if target.id in assignments:
                raise ValueError(f"Multiple assignments for config setting {target.id}.")
            assignments[target.id] = value
            targets[target.id] = target

    missing = updates.keys() - assignments.keys()
    if missing:
        raise ValueError(
            "Config settings must have a simple top-level assignment: "
            + ", ".join(sorted(missing))
        )
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Store)
            and node.id in targets
            and node is not targets[node.id]
        ):
            raise ValueError(f"Multiple assignments for config setting {node.id}.")

    # AST columns count UTF-8 bytes, not Python string characters.
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", source)
    starts = []
    position = 0
    for line in lines:
        starts.append(position)
        position += len(line)

    def offset(line_number: int, byte_column: int) -> int:
        prefix = lines[line_number - 1].encode("utf-8")[:byte_column].decode("utf-8")
        return starts[line_number - 1] + len(prefix)

    replacements = []
    for name, value in updates.items():
        node = assignments[name]
        # ASCII escapes preserve quotes, path separators and Unicode even in
        # config files using a non-UTF-8 source encoding.
        literal = ascii(value)
        decoded = ast.literal_eval(literal)
        if type(decoded) is not type(value) or decoded != value:
            raise ValueError(f"Config setting {name} is not a round-trip-safe literal.")
        try:
            previous = ast.literal_eval(node)
        except (ValueError, SyntaxError):
            previous = object()
        if type(previous) is type(value) and previous == value:
            continue
        replacements.append((
            offset(node.lineno, node.col_offset),
            offset(node.end_lineno, node.end_col_offset),
            literal,
        ))

    for start, end, literal in sorted(replacements, reverse=True):
        source = source[:start] + literal + source[end:]
    compile(source, filename, "exec")  # Validate without executing user code.
    return source


def update_config_file(path: Path, updates: Mapping[str, Any]) -> None:
    """Replace selected value expressions, validating before an atomic rename."""
    path = Path(path).resolve(strict=True)
    original = path.read_bytes()
    encoding, _ = tokenize.detect_encoding(io.BytesIO(original).readline)
    source = original.decode(encoding)
    updated = _replace_assignments(source, updates, str(path)).encode(encoding)
    if updated == original:
        return

    temporary = None
    try:
        # Keep the temporary file on the same filesystem as the config.
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.",
            suffix=".tmp", delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        shutil.copymode(path, temporary)
        if path.read_bytes() != original:
            raise OSError("Config changed while it was being edited; retry the operation.")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
