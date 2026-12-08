"""Resume deterministic stages from committed blocks in stable input order."""
from .strategy import STRATEGIES, best, descriptors, exposure, normalize, score


def resume(kind, inputs, k, parts, save, block_size):
    """Each part stores the next input offset and this block's output together."""
    units = inputs[0] if kind in ("factor", "score") else (
        sorted(inputs[0]) if kind == "stats" else list(STRATEGIES)
    )
    start = parts[-1]["end"] if parts else 0
    step = block_size if kind in ("factor", "score") else 1
    for offset in range(start, len(units), step):
        end = min(offset + step, len(units))
        block = units[offset:end]
        if kind == "factor":
            value = [exposure(stock) for stock in block]
        elif kind == "score":
            value = score(block, inputs[1], k)
        elif kind == "stats":
            key = block[0]
            value = normalize([{key: summary[key]} for summary in inputs])
        elif kind == "merge":
            name = block[0]
            value = {name: best([row for group in inputs for row in group[name]], k)}
        else:
            raise ValueError(kind)
        part = {"end": end, "value": value}
        save(len(parts), part)
        parts.append(part)

    if kind == "factor":
        rows = [row for part in parts for row in part["value"]]
        return rows, descriptors(rows)
    if kind == "score":
        return {name: best([r for part in parts for r in part["value"][name]], k)
                for name in STRATEGIES}, None
    return {key: value for part in parts for key, value in part["value"].items()}, None
