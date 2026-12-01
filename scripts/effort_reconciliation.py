"""Compare dated increments of reported work with one saved staffing calendar."""
from collections import defaultdict, deque

MAX_INCREMENTS = 128


class Flow:
    """Integer residual network. Reverse arcs allow relocation of earlier work."""
    def __init__(self):
        self.residual = defaultdict(dict)
        self.edges = []

    def connect(self, start, end, capacity):
        self.residual[start][end] = capacity
        self.residual[end][start] = 0
        self.edges.append((start, end, capacity))

    def levels(self):
        level = {('source',): 0}
        queue = deque(level)
        while queue:
            node = queue.popleft()
            for other, room in self.residual[node].items():
                if room and other not in level:
                    level[other] = level[node] + 1
                    queue.append(other)
        return level

    def maximize(self, demand):
        total = 0
        sink = ('sink',)
        while total < demand:
            level = self.levels()
            if sink not in level:
                break
            choices = {key: iter(self.residual[key]) for key in level}
            next_edge = {key: next(items, None) for key, items in choices.items()}

            def augment(node, limit):
                if node == sink:
                    return limit
                while (other := next_edge[node]) is not None:
                    room = self.residual[node][other]
                    if room and level.get(other) == level[node] + 1:
                        sent = augment(other, min(room, limit))
                        if sent:
                            self.residual[node][other] -= sent
                            self.residual[other][node] += sent
                            return sent
                    next_edge[node] = next(choices[node], None)
                return 0

            while total < demand and (added := augment(('source',), demand - total)):
                total += added
        return total


def reconcile(calendar, increments):
    if not increments:
        return {'status': 'no_reported_effort', 'required': 0, 'increments': []}
    # One interval per positive cumulative increment. Successive increments for
    # a task never overlap, so one arc of capacity period length enforces its cap.
    boundaries = {v for row in increments for v in (row['first'], row['last'] + 1)}
    lo, hi = min(boundaries), max(boundaries)
    for windows in calendar['outages'].values():
        for first, last in windows:
            boundaries.update(v for v in (first, last + 1) if lo < v < hi)
    boundaries = sorted(boundaries)
    periods = list(zip(boundaries, boundaries[1:]))
    workers = int(calendar['workers'])
    graph = Flow()
    work_edges = defaultdict(list)
    rows = [{**row, 'placement': []} for row in increments]
    required = sum(row['effort'] for row in rows)
    for i, row in enumerate(rows):
        graph.connect(('source',), ('increment', i), row['effort'])
    for first, stop in periods:
        width = stop - first
        active = [i for i, row in enumerate(rows) if row['first'] <= first and stop - 1 <= row['last']]
        if not active:
            continue
        period = ('period', first, stop - 1)
        graph.connect(period, ('sink',), workers * width)
        for role in sorted({rows[i]['role'] for i in active}):
            capacity = calendar['role_caps'].get(role, workers)
            if any(a <= first <= b for a, b in calendar['outages'].get(role, [])):
                capacity = 0
            slot = ('role', role, first, stop - 1)
            graph.connect(slot, period, min(workers, capacity) * width)
            for i in active:
                if rows[i]['role'] == role:
                    graph.connect(('increment', i), slot, width)
                    work_edges[first, stop].append((i, slot))

    maximum = graph.maximize(required)
    for (first, stop), edges in work_edges.items():
        width = stop - first
        offset = 0
        # Lay each role's contiguous block around the same ring of waves. A
        # task consumes at most one turn; each role and the combined block
        # consume at most their respective limits per wave.
        for i, slot in edges:
            used = width - graph.residual['increment', i][slot]
            if not used:
                continue
            start = first + offset % width
            part = min(used, stop - start)
            spans = rows[i]['placement']
            if used > part:
                spans.append([first, first + used - part - 1])
            spans.append([start, start + part - 1])
            offset += used
    result = {'status': 'fits' if maximum == required else 'shortfall',
              'required': required, 'maximum_placeable': maximum,
              'shortfall': required - maximum, 'increments': rows}
    if maximum < required:
        reachable = graph.levels()
        # Include zero-capacity boundaries, e.g. a completely unavailable role.
        result['minimum_cut'] = [{'from': a, 'to': b, 'capacity': cap}
                                 for a, b, cap in graph.edges if a in reachable and b not in reachable]
    return result
