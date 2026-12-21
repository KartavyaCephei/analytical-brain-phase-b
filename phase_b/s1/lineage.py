"""SQL lineage for column policy and loader diagnostics."""
from collections import defaultdict

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError


class Lineage:
    def __init__(self, model):
        self.inputs = {}
        self.readers = defaultdict(set)
        self.invalid = set()
        self.sums = set()
        members = model.fields | model.metrics
        datasets = {name.casefold(): name for name in model.ds}
        names = {mid.casefold(): mid for mid in members}
        for mid, member in members.items():
            dataset = mid.split(".", 1)[0]
            sql = member["expression"]["sql"]
            try:
                trees = sqlglot.parse(sql, read=model.dialect)
            except SqlglotError:
                self.invalid.add(mid)
                continue
            if len(trees) != 1 or trees[0] is None:
                self.invalid.add(mid)
                continue
            tree = trees[0]
            inputs = set()
            for col in tree.find_all(exp.Column):
                source = datasets.get(col.table.casefold(), dataset)
                key = f"{source}.{col.name}".casefold()
                inputs.add(names.get(key, key))
            ext = model.metric_ext.get(mid)
            if ext and ext.ratio:
                inputs.update(f"{dataset}.{part}" for part in ext.ratio)
            if mid in model.metrics and tree.find(exp.Add):
                self.sums.add(mid)
            self.inputs[mid] = inputs
            for source in inputs:
                self.readers[source].add(mid)

    def expand(self, seeds):
        # Seed source columns only for explicit blocks. A downstream ratio
        # must not taint its independent denominator.
        blocked = self.invalid.union(seeds)
        pending = list(blocked)
        for mid in seeds:
            pending.extend(self.inputs.get(mid, ()))
        while pending:
            source = pending.pop()
            for reader in self.readers[source] - blocked:
                blocked.add(reader)
                pending.append(reader)
        return frozenset(blocked)
