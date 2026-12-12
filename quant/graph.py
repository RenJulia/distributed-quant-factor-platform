from graphlib import TopologicalSorter
from types import MappingProxyType


class TaskGraph:
    """Represent task IDs and their incoming edges as an immutable adjacency map."""

    def __init__(self, dependencies):
        self.dependencies = MappingProxyType({name: tuple(parents) for name, parents in dependencies.items()})
        for name, parents in self.dependencies.items():
            if not name or len(name) > 80 or len(set(parents)) != len(parents):
                raise ValueError(f"无效节点或重复依赖：{name}")
            if set(parents) - self.dependencies.keys():
                raise ValueError(f"存在未知的前置节点：{name}")
        self.order = tuple(TopologicalSorter(self.dependencies).static_order())

    @property
    def nodes(self):
        return tuple(self.dependencies)

    @property
    def terminals(self):
        has_successors = {parent for parents in self.dependencies.values() for parent in parents}
        return tuple(name for name in self.order if name not in has_successors)

    @property
    def edges(self):
        return [(parent, child) for child, parents in self.dependencies.items() for parent in parents]
