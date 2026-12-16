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
    if implementation is None:
        raise ValueError("缺少策略入口。请在文件末尾添加 STRATEGY = 你的策略类名()")
    if not callable(getattr(implementation, "prepare", None)):
        raise ValueError("缺少 prepare(self, params)。没有参数时可直接返回空字典 {}")
    if not callable(getattr(implementation, "workflow", None)):
        raise ValueError("缺少 workflow(self, data, params)。请按标准策略模板填写计算步骤并返回最终结果引用")
    return implementation
