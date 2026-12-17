"""Order approved outputs and recheck downstream contracts after a repair."""

from collections.abc import Callable
from graphlib import CycleError, TopologicalSorter
from pathlib import Path


def ordered(goals: dict[str, str], edges: dict[str, list[str]]) -> dict[str, str]:
    if set(edges) != set(goals):
        raise ValueError("Incomplete dependency graph")
    for name, needs in edges.items():
        if not isinstance(needs, list) or any(
            not isinstance(item, str) or item not in goals or item == name for item in needs
        ):
            raise ValueError(f"Invalid dependency for {name}")
    try:
        order = TopologicalSorter(edges).static_order()
        return {name: goals[name] for name in order}
    except CycleError as error:
        raise ValueError(f"Cyclic dependencies: {error.args[1]}") from error


def affected(name: str, goals: dict[str, str], edges: dict[str, list[str]]) -> list[str]:
    dirty = {name}
    for candidate in goals:
        if dirty.intersection(edges[candidate]):
            dirty.add(candidate)
    return [path for path in goals if path in dirty]


def dependencies(
    root: Path, name: str, edges: dict[str, list[str]], describe: Callable[[Path], str]
) -> str:
    parts = []
    for item in edges[name]:
        path = root / item
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Missing or unsafe prerequisite {item}")
        parts.append(f"Verified dependency {item}:\n{describe(path)[:1600]}")
    return "\n".join(parts)[:4800]
