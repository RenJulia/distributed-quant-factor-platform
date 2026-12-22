"""Market bar interface shared by importers, planning and the research guide."""
import polars as pl

from . import storage

# Dates stay ISO strings to match strategy joins and date-range filters.
_COMMON = {
    "instrument_id": "股票唯一标识", "ticker": "股票代码", "trade_date": "交易日期（YYYY-MM-DD）",
    "open": "开盘价", "high": "最高价", "low": "最低价", "close": "收盘价",
    "volume": "成交量", "amount": "成交额", "factor": "数据源提供的调整因子",
    "ambiguous": "同一股票同日有重复记录时为真",
}
_EXTRA = {
    "bovdb": {"id_ticker": "原始股票编号", "average": "原表平均价", "buy_offer": "买入报价",
              "sell_offer": "卖出报价", "business": "成交笔数"},
    "qlib": {"adjclose": "原始 adjclose 列", "change": "原始价格变化率", "vwap": "成交量加权平均价",
             "qlib_volume": "原始成交量（未换算）", "qlib_amount": "原始成交额（千元）"},
}


def standardize(frame, market):
    """Preserve market-specific fields while unifying shared names and types."""
    columns = [*_COMMON, *_EXTRA[market]]
    if set(frame.columns) != set(columns):
        raise ValueError(f"{market} 行情字段与约定不一致：{sorted(set(columns)^set(frame.columns))}")
    types = {"instrument_id": pl.String, "ticker": pl.String, "trade_date": pl.String,
             "ambiguous": pl.Boolean, "id_ticker": pl.Int64, "business": pl.Int64}
    return frame.select(columns).cast({k: types.get(k, pl.Float64) for k in columns})


def dictionary(source):
    manifest = storage.catalog(source)
    market = manifest.get("market")
    if market == "cn_1min":
        descriptions = {**_COMMON, "timestamp":"分钟时间戳（北京时间，含 09:30 开盘记录）",
                        "volume":"该分钟成交量（股）", "amount":"该分钟成交额（元）",
                        "adjusted_close":"经原价核对的 Qlib 复权日收盘价，仅在 15:00 提供，其余为空"}
        return [{"name":k, "type":v, "description":descriptions[k]} for k,v in manifest["fields"].items()]
    if market not in _EXTRA:
        return []
    descriptions = {**_COMMON, **_EXTRA[market]}
    if market == "qlib":
        descriptions.update(volume="成交量（按源数据口径折算为股）", amount="成交额（人民币元）",
                            close="Qlib 调整后收盘价", factor="Qlib 原始调整因子，勿对 close 重复调整")
    else:
        descriptions.update(volume="成交量（股，原 amount_stock）", amount="成交额（本币）",
                            factor="BovDB 调整因子，收益率计算使用 close ÷ factor")
    return [{"name": k, "type": manifest["fields"][k], "description": descriptions[k]}
            for k in descriptions if k in manifest["fields"]]


def required_fields(implementation):
    fields = getattr(implementation, "market_fields", ())
    if not isinstance(fields, (tuple, list)) or not all(isinstance(k, str) for k in fields):
        raise ValueError("market_fields 请填写行情字段名列表")
    return fields


def load_bars(ref, fields=()):
    """Project columns without changing their units or the original adjustment factor."""
    frame = pl.scan_parquet(storage.path_for(ref["parquet"]))
    if fields:
        frame = frame.select(list(dict.fromkeys(["instrument_id", "trade_date", *fields])))
    # Qlib close already includes price adjustments. Keep factor visible as supplied.
    if ref.get("market") == "qlib" and (not fields or "close" in fields):
        frame = frame.with_columns(_return_price=pl.col("close"))
    return frame.collect()
