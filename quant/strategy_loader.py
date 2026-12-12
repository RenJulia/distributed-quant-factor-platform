"""Load the strategy interface shared by submission and execution."""

# 输入完整源码，输出策略实例
def strategy(source):
    # 确认收到字符串，限制源码大小不超过256
    if not isinstance(source, str) or not 0 < len(source.encode()) <= 256 * 1024:
        raise ValueError("策略文件须为 256 KiB 以内的 Python 源码")
    # 准备源码执行时的变量字典
    namespace = {"__name__": "research_strategy"}
    exec(compile(source, "<research strategy>", "exec"), namespace)
    implementation = namespace.get("STRATEGY")
    if not all(callable(getattr(implementation, name, None)) for name in ("prepare", "compute")):
        raise ValueError("策略文件需导出 STRATEGY，并实现 prepare 和 compute")
    return implementation
