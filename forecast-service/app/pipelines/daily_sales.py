"""Module pipeline tổng hợp và nạp bảng daily_sales cho forecast-service (Task #109).

Bao gồm:
1. Hàm thuần `build_daily_sales(...)`: Xử lý toàn bộ logic tính toán bằng pandas vectorized
   trong bộ nhớ (tốc độ cao, không truy cập DB bên trong).
2. Lớp `StockoutScheduleProvider`: Provider đọc lịch stockout từ JSON (dễ dàng thay thế sau này).
3. Lớp `DailySalesPipeline`: Đọc dữ liệu từ PostgreSQL qua SELECT tham số hóa,
   nạp vào CSDL bằng bảng tạm + COPY + INSERT ... ON CONFLICT DO UPDATE (Idempotent).
4. CLI: Giao diện dòng lệnh hỗ trợ --start-date, --end-date, --dry-run.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta
import io
import json
import logging
import math
import os
from pathlib import Path
import sys
import time as time_mod
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

# Chèn thư mục gốc forecast-service vào sys.path để import an toàn (theo chỉ thị A1)
_MODULE_DIR = Path(__file__).resolve().parent
_SERVICE_DIR = _MODULE_DIR.parents[1]
if str(_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVICE_DIR))

try:
    from scripts import config
except ImportError as err:
    raise ImportError(f"Không thể import scripts.config từ {_SERVICE_DIR}: {err}") from err

from app.db.connection import get_db_connection

logger = logging.getLogger(__name__)

# Múi giờ chuẩn hệ thống
TIMEZONE_VN = ZoneInfo("Asia/Ho_Chi_Minh")

# Chuẩn hóa trạng thái, nguồn và chính sách chất lượng lịch sử stockout (#432)
STOCKOUT_STATUS_FULL_DAY = "FULL_DAY"
STOCKOUT_STATUS_PARTIAL_DAY = "PARTIAL_DAY"
STOCKOUT_STATUS_NONE = "NONE"
STOCKOUT_STATUS_UNKNOWN = "UNKNOWN"
VALID_STOCKOUT_STATUSES = {
    STOCKOUT_STATUS_FULL_DAY,
    STOCKOUT_STATUS_PARTIAL_DAY,
    STOCKOUT_STATUS_NONE,
    STOCKOUT_STATUS_UNKNOWN,
}

STOCKOUT_SOURCE_JSON = "JSON_BENCHMARK"
STOCKOUT_SOURCE_DB = "DB_LEDGER"
STOCKOUT_SOURCE_MISSING_OVERRIDE = "MISSING_OVERRIDE"
STOCKOUT_SOURCE_LEGACY = "LEGACY"
STOCKOUT_SOURCE_UNKNOWN = "UNKNOWN"
STOCKOUT_SOURCE_MIXED = "MIXED"

STOCKOUT_DEF_JSON = "JSON_SCHEDULE_FULL_AND_MID_DAY"
STOCKOUT_DEF_DB_FULL_DAY_VN = "FULL_DAY_VN_LEDGER"
STOCKOUT_DEF_LEGACY = "LEGACY_UNVERIFIED"
STOCKOUT_DEF_UNKNOWN = "UNKNOWN"

STOCKOUT_POLICY_BLOCK = "block"
STOCKOUT_POLICY_WARN = "warn"


class InsufficientStockoutHistoryError(ValueError):
    """Ném ra khi lịch sử tồn kho để suy stockout bị thiếu hoặc trộn nguồn dưới chính sách block (#432)."""

    def __init__(self, message: str, quality_summary: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.quality_summary = quality_summary or {}


def normalize_stockout_policy(policy: Optional[str], default: str = STOCKOUT_POLICY_BLOCK) -> str:
    """Chuẩn hóa chính sách xử lý thiếu lịch sử stockout ('block' hoặc 'warn')."""
    raw = (policy if policy is not None else default).strip().lower()
    if raw not in (STOCKOUT_POLICY_BLOCK, STOCKOUT_POLICY_WARN):
        raise ValueError(f"Chính sách stockout không hợp lệ: '{policy}'. Chỉ chấp nhận 'block' hoặc 'warn'.")
    return raw


def _resolve_stockout_definition(stockout_source: str) -> str:
    if stockout_source == STOCKOUT_SOURCE_JSON:
        return STOCKOUT_DEF_JSON
    if stockout_source == STOCKOUT_SOURCE_DB:
        return STOCKOUT_DEF_DB_FULL_DAY_VN
    if stockout_source == STOCKOUT_SOURCE_LEGACY:
        return STOCKOUT_DEF_LEGACY
    return STOCKOUT_DEF_UNKNOWN


def assess_daily_sales_stockout_quality(
    df_daily: pd.DataFrame,
    default_source: Optional[str] = None,
) -> Dict[str, Any]:
    """Đánh giá độ phủ lịch sử stockout, provenance nguồn và cảnh báo chất lượng dữ liệu (#432)."""
    total_rows = int(len(df_daily))
    warnings: List[str] = []

    if total_rows == 0:
        src = default_source or STOCKOUT_SOURCE_UNKNOWN
        return {
            "total_rows": 0,
            "stockout_source": src,
            "stockout_definition": _resolve_stockout_definition(src),
            "full_day_count": 0,
            "partial_day_count": 0,
            "in_stock_count": 0,
            "unknown_count": 0,
            "known_count": 0,
            "coverage_ratio": 1.0,
            "data_quality_status": "COMPLETE",
            "warnings": warnings,
        }

    # Xác định provenance nguồn stockout
    if "stockout_source" in df_daily.columns:
        raw_sources = {
            str(val).strip()
            for val in df_daily["stockout_source"].dropna().unique()
            if str(val).strip()
        }
    else:
        raw_sources = {default_source} if default_source else {STOCKOUT_SOURCE_LEGACY}

    if len(raw_sources) > 1:
        resolved_source = STOCKOUT_SOURCE_MIXED
        warnings.append(
            f"Phát hiện trộn nhiều nguồn stockout trong cùng tập dữ liệu ({sorted(raw_sources)}); "
            "không được so sánh hoặc trộn nguồn JSON benchmark và DB ledger mà không giải thích."
        )
    elif len(raw_sources) == 1:
        resolved_source = next(iter(raw_sources))
    else:
        resolved_source = default_source or STOCKOUT_SOURCE_UNKNOWN

    has_status_col = "stockout_status" in df_daily.columns

    # Dữ liệu cũ thiếu metadata/cột provenance: giữ dấu LEGACY, tuyệt đối không suy false thành NONE hay COMPLETE
    if not has_status_col or resolved_source == STOCKOUT_SOURCE_LEGACY:
        if "stockout" in df_daily.columns:
            stock_series = df_daily["stockout"]
            true_count = int((stock_series == True).fillna(False).sum())
        else:
            true_count = 0
        unverified_count = max(0, total_rows - true_count)
        coverage_ratio = round(true_count / total_rows, 6) if total_rows > 0 else 0.0
        if resolved_source != STOCKOUT_SOURCE_MIXED:
            resolved_source = STOCKOUT_SOURCE_LEGACY
            quality_status = "LEGACY_UNVERIFIED"
        else:
            quality_status = "MIXED_SOURCE"
        warnings.append(
            f"Dữ liệu legacy thiếu metadata stockout_status/stockout_source: "
            f"{unverified_count:,}/{total_rows:,} ô stockout=False/NULL cũ không đủ bằng chứng để suy ra NONE (còn hàng) "
            "và không được đánh dấu COMPLETE."
        )
        return {
            "total_rows": total_rows,
            "stockout_source": resolved_source,
            "stockout_definition": _resolve_stockout_definition(resolved_source),
            "full_day_count": true_count,
            "partial_day_count": 0,
            "in_stock_count": 0,
            "unknown_count": unverified_count,
            "known_count": true_count,
            "coverage_ratio": coverage_ratio,
            "data_quality_status": quality_status,
            "warnings": warnings,
        }

    # Đếm phân bố trạng thái stockout khi đã có stockout_status
    statuses = df_daily["stockout_status"].fillna(STOCKOUT_STATUS_UNKNOWN).astype(str)
    if "stockout" in df_daily.columns:
        # Nếu cột stockout là NULL/NA mà status không phải UNKNOWN vẫn coi là UNKNOWN để bảo toàn tính nhất quán
        na_mask = df_daily["stockout"].isna()
        if bool(na_mask.any()):
            statuses = statuses.where(~na_mask, STOCKOUT_STATUS_UNKNOWN)

    counts = statuses.value_counts().to_dict()
    full_day_count = int(counts.get(STOCKOUT_STATUS_FULL_DAY, 0))
    partial_day_count = int(counts.get(STOCKOUT_STATUS_PARTIAL_DAY, 0))
    in_stock_count = int(counts.get(STOCKOUT_STATUS_NONE, 0))
    unknown_count = int(counts.get(STOCKOUT_STATUS_UNKNOWN, 0))
    known_count = max(0, total_rows - unknown_count)
    coverage_ratio = round(known_count / total_rows, 6) if total_rows > 0 else 1.0

    if resolved_source == STOCKOUT_SOURCE_MIXED:
        quality_status = "MIXED_SOURCE"
    elif resolved_source == STOCKOUT_SOURCE_MISSING_OVERRIDE:
        quality_status = "MISSING_HISTORY"
        warnings.append(
            "Thiếu file lịch stockout và đang chạy với --allow-missing-stockout: "
            f"{total_rows:,} ô bị gán UNKNOWN (không có nhãn stockout tin cậy)."
        )
    elif unknown_count == total_rows and total_rows > 0:
        quality_status = "MISSING_HISTORY"
        warnings.append(
            f"Thiếu hoàn toàn lịch sử tồn kho từ nguồn '{resolved_source}': "
            f"{unknown_count:,}/{total_rows:,} ô (100.00%) là UNKNOWN; "
            "không được diễn giải kết quả này là 0 stockout hay dữ liệu đầy đủ."
        )
    elif unknown_count > 0:
        quality_status = "PARTIAL_HISTORY"
        warnings.append(
            f"Lịch sử tồn kho từ nguồn '{resolved_source}' chưa phủ đủ kỳ: "
            f"{unknown_count:,}/{total_rows:,} ô là UNKNOWN (độ phủ {coverage_ratio * 100:.2f}%)."
        )
    else:
        quality_status = "COMPLETE"

    return {
        "total_rows": total_rows,
        "stockout_source": resolved_source,
        "stockout_definition": _resolve_stockout_definition(resolved_source),
        "full_day_count": full_day_count,
        "partial_day_count": partial_day_count,
        "in_stock_count": in_stock_count,
        "unknown_count": unknown_count,
        "known_count": known_count,
        "coverage_ratio": coverage_ratio,
        "data_quality_status": quality_status,
        "warnings": warnings,
    }


# ==============================================================================
# 1. HÀM THUẦN BIẾN ĐỔI DỮ LIỆU (PURE FUNCTION - VECTORIZED PANDAS)
# ==============================================================================


def _ensure_vn_timezone(series: pd.Series) -> pd.Series:
    """Chuyển đổi Series timestamp sang múi giờ Asia/Ho_Chi_Minh an toàn bằng pandas (chỉ thị A2)."""
    ts = pd.to_datetime(series)
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize("UTC").dt.tz_convert("Asia/Ho_Chi_Minh")
    else:
        ts = ts.dt.tz_convert("Asia/Ho_Chi_Minh")
    return ts


def _extract_available_after(df: pd.DataFrame) -> pd.Series:
    """Tính số dư khả dụng (on_hand_after - reserved_after) từ DataFrame sổ kho."""
    if "available_after" in df.columns:
        return df["available_after"].astype(np.int64)
    return (df["on_hand_after"].astype(np.int64) - df["reserved_after"].astype(np.int64))


def _classify_day_intervals(
    day_start: datetime,
    day_end: datetime,
    init_avail: int,
    txs: Sequence[Tuple[datetime, int]],
) -> Tuple[str, bool, int]:
    """Phân loại trạng thái stockout cả ngày VN theo tổng thời lượng khả dụng > 0 vs <= 0."""
    curr_avail = init_avail
    curr_time = day_start
    zero_seconds = 0.0
    pos_seconds = 0.0

    for tx_ts, tx_avail in txs:
        dt_sec = (tx_ts - curr_time).total_seconds()
        if dt_sec > 0.0:
            if curr_avail <= 0:
                zero_seconds += dt_sec
            else:
                pos_seconds += dt_sec
        curr_avail = tx_avail
        curr_time = tx_ts

    tail_sec = (day_end - curr_time).total_seconds()
    if tail_sec > 0.0:
        if curr_avail <= 0:
            zero_seconds += tail_sec
        else:
            pos_seconds += tail_sec

    if pos_seconds <= 0.0 and zero_seconds > 0.0:
        return STOCKOUT_STATUS_FULL_DAY, True, curr_avail
    if zero_seconds <= 0.0 and pos_seconds > 0.0:
        return STOCKOUT_STATUS_NONE, False, curr_avail
    return STOCKOUT_STATUS_PARTIAL_DAY, False, curr_avail


def compute_daily_stockout_from_ledger(
    branch_ids: Sequence[int],
    product_ids: Sequence[int],
    start_date: date,
    end_date: date,
    df_opening: Optional[pd.DataFrame] = None,
    df_transactions: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Suy trạng thái hết hàng theo ngày lịch Việt Nam (00:00..24:00 Asia/Ho_Chi_Minh) từ sổ kho (#432).

    Quy tắc:
    1. Số dư mở đầu (opening balance) tại mốc start_ts = start_date 00:00:00+07 xác định từ
       giao dịch mới nhất có created_at <= start_ts (sắp theo created_at DESC, id DESC).
    2. Trong ngày [day_start, day_end), giao dịch được sắp xác định theo (created_at ASC, id ASC).
    3. Nếu đã có số dư mở đầu ngày:
       - Ngày không có giao dịch dùng carry-forward từ cuối ngày hôm trước.
       - Chỉ gán FULL_DAY (stockout=True) khi tổng thời lượng có available > 0 bằng 0
         (tức khả dụng <= 0 xuyên suốt cả ngày VN theo BA §9).
       - Nếu có cả khoảng <= 0 và khoảng > 0 trong ngày -> PARTIAL_DAY (stockout=False).
       - Nếu cả ngày > 0 -> NONE (stockout=False).
    4. Nếu chưa có số dư mở đầu tại day_start (thiếu lịch sử trước khi có giao dịch đầu tiên > day_start):
       - Ngày đó là UNKNOWN (không âm thầm gán thành False); từ ngày kế tiếp áp dụng carry-forward.
    """
    columns = ["sale_date", "branch_id", "product_id", "stockout_status", "stockout"]
    if start_date > end_date:
        return pd.DataFrame(columns=columns)

    active_branches = {int(b) for b in branch_ids}
    active_products = {int(p) for p in product_ids}
    if not active_branches or not active_products:
        return pd.DataFrame(columns=columns)

    start_ts = datetime.combine(start_date, time.min, tzinfo=TIMEZONE_VN)
    end_ts = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=TIMEZONE_VN)

    opening_frames: List[pd.DataFrame] = []
    if df_opening is not None and not df_opening.empty:
        op = df_opening.copy()
        op["branch_id"] = op["branch_id"].astype(np.int64)
        op["product_id"] = op["product_id"].astype(np.int64)
        op = op[op["branch_id"].isin(active_branches) & op["product_id"].isin(active_products)]
        if not op.empty:
            op["_avail"] = _extract_available_after(op)
            op["_ts_vn"] = _ensure_vn_timezone(op["created_at"]) if "created_at" in op.columns else start_ts
            op = op[op["_ts_vn"] <= start_ts]
            if not op.empty:
                op["_tx_id"] = op["id"].astype(np.int64) if "id" in op.columns else np.arange(len(op), dtype=np.int64)
                op["_has_id"] = "id" in op.columns
                opening_frames.append(op[["branch_id", "product_id", "_ts_vn", "_tx_id", "_avail", "_has_id"]])

    tx_by_pair_day: Dict[Tuple[int, int], Dict[date, List[Tuple[datetime, int]]]] = {}
    if df_transactions is not None and not df_transactions.empty:
        tx = df_transactions.copy()
        tx["branch_id"] = tx["branch_id"].astype(np.int64)
        tx["product_id"] = tx["product_id"].astype(np.int64)
        tx = tx[tx["branch_id"].isin(active_branches) & tx["product_id"].isin(active_products)]
        if not tx.empty:
            tx["_avail"] = _extract_available_after(tx)
            tx["_ts_vn"] = _ensure_vn_timezone(tx["created_at"])
            tx["_tx_id"] = tx["id"].astype(np.int64) if "id" in tx.columns else np.arange(len(tx), dtype=np.int64)
            tx["_has_id"] = "id" in tx.columns

            # Giao dịch <= start_ts (bao gồm đúng 00:00:00+07 ngày start_date) chỉ tính vào opening 1 lần
            pre_tx = tx[tx["_ts_vn"] <= start_ts]
            if not pre_tx.empty:
                opening_frames.append(pre_tx[["branch_id", "product_id", "_ts_vn", "_tx_id", "_avail", "_has_id"]])

            win_tx = tx[(tx["_ts_vn"] > start_ts) & (tx["_ts_vn"] < end_ts)]
            if not win_tx.empty:
                win_tx = win_tx.sort_values(["branch_id", "product_id", "_ts_vn", "_tx_id"], kind="mergesort")
                win_tx["_sale_date"] = win_tx["_ts_vn"].dt.date
                for b_id, p_id, s_date, ts_val, avail in zip(
                    win_tx["branch_id"],
                    win_tx["product_id"],
                    win_tx["_sale_date"],
                    win_tx["_ts_vn"].tolist(),
                    win_tx["_avail"],
                ):
                    pair = (int(b_id), int(p_id))
                    pair_days = tx_by_pair_day.setdefault(pair, {})
                    pair_days.setdefault(s_date, []).append((ts_val, int(avail)))

    opening_map: Dict[Tuple[int, int], int] = {}
    if opening_frames:
        op_all = pd.concat(opening_frames, ignore_index=True)
        op_all = op_all.sort_values(["branch_id", "product_id", "_ts_vn", "_tx_id"], kind="mergesort")
        op_all = op_all.drop_duplicates(subset=["branch_id", "product_id"], keep="last")
        for b_id, p_id, avail in zip(op_all["branch_id"], op_all["product_id"], op_all["_avail"]):
            opening_map[(int(b_id), int(p_id))] = int(avail)

    all_pairs = sorted(set(opening_map.keys()) | set(tx_by_pair_day.keys()))
    if not all_pairs:
        return pd.DataFrame(columns=columns)

    delta_days = (end_date - start_date).days
    date_list = [start_date + timedelta(days=i) for i in range(delta_days + 1)]
    day_bounds = [
        (
            d,
            datetime.combine(d, time.min, tzinfo=TIMEZONE_VN),
            datetime.combine(d + timedelta(days=1), time.min, tzinfo=TIMEZONE_VN),
        )
        for d in date_list
    ]

    records: List[Tuple[date, int, int, str, Optional[bool]]] = []
    for pair in all_pairs:
        b_id, p_id = pair
        carry_avail: Optional[int] = opening_map.get(pair)
        pair_days = tx_by_pair_day.get(pair, {})

        for d, day_start, day_end in day_bounds:
            day_txs = pair_days.get(d)

            if carry_avail is None:
                if not day_txs:
                    # Chưa có bất kỳ giao dịch/opening nào tính tới ngày d -> UNKNOWN
                    continue

                first_ts, first_avail = day_txs[0]
                if first_ts > day_start:
                    # Thiếu opening đầu ngày trước giao dịch đầu tiên -> ngày d là UNKNOWN (stockout=None),
                    # nhưng cập nhật carry_avail cuối ngày d cho các ngày d+1 trở đi.
                    records.append((d, b_id, p_id, STOCKOUT_STATUS_UNKNOWN, None))
                    carry_avail = day_txs[-1][1]
                    continue

                status_str, is_stk, carry_avail = _classify_day_intervals(
                    day_start, day_end, first_avail, day_txs[1:]
                )
                records.append((d, b_id, p_id, status_str, is_stk))
                continue

            if not day_txs:
                # Ngày không có giao dịch: carry-forward nguyên trạng từ ngày hôm trước
                is_stk = carry_avail <= 0
                status_str = STOCKOUT_STATUS_FULL_DAY if is_stk else STOCKOUT_STATUS_NONE
                records.append((d, b_id, p_id, status_str, is_stk))
                continue

            status_str, is_stk, carry_avail = _classify_day_intervals(
                day_start, day_end, carry_avail, day_txs
            )
            records.append((d, b_id, p_id, status_str, is_stk))

    if not records:
        return pd.DataFrame(columns=columns)

    return pd.DataFrame.from_records(records, columns=columns)


def build_daily_sales(
    df_orders: pd.DataFrame,
    df_order_items: pd.DataFrame,
    df_returns: pd.DataFrame,
    df_return_items: pd.DataFrame,
    df_promotions: pd.DataFrame,
    df_promo_branches: pd.DataFrame,
    df_promo_products: pd.DataFrame,
    df_branches: pd.DataFrame,
    df_products: pd.DataFrame,
    stockout_schedule_data: Any,
    start_date: date,
    end_date: date,
    stockout_source: Optional[str] = None,
) -> pd.DataFrame:
    """Hàm thuần tổng hợp dữ liệu bảng daily_sales (Vectorized - Không truy cập DB).

    Xử lý siêu tốc bằng các phép toán vectorized của pandas, đảm bảo không sử dụng
    vòng lặp chậm trên 1,095 triệu dòng.
    """
    # -------------------------------------------------------------------------
    # 1. TẠO KHUNG CARTESIAN PRODUCT ĐẦY ĐỦ (NGÀY 0)
    # -------------------------------------------------------------------------
    active_branches = df_branches
    if "is_active" in active_branches.columns:
        active_branches = active_branches[active_branches["is_active"] == True]
    branch_ids = np.sort(active_branches["id"].astype(np.int64).unique())

    active_products = df_products
    if "is_active" in active_products.columns:
        active_products = active_products[active_products["is_active"] == True]
    product_ids = np.sort(active_products["id"].astype(np.int64).unique())

    delta_days = (end_date - start_date).days
    date_list = [start_date + timedelta(days=i) for i in range(delta_days + 1)]

    # MultiIndex Cartesian Product
    cartesian_idx = pd.MultiIndex.from_product(
        [date_list, branch_ids, product_ids],
        names=["sale_date", "branch_id", "product_id"],
    )
    df_base = pd.DataFrame(index=cartesian_idx).reset_index()

    # -------------------------------------------------------------------------
    # 2. TÍNH DOANH THU THỰC CHO MỌI ORDER_ITEM (BA §5.2 / BR-10)
    # -------------------------------------------------------------------------
    order_item_net_rev_map: Dict[int, int] = {}
    if not df_order_items.empty:
        if not df_orders.empty:
            df_oi_merged = df_order_items.merge(
                df_orders[["id", "discount"]].rename(columns={"id": "order_id", "discount": "order_discount"}),
                on="order_id",
                how="left",
            )
            df_oi_merged["order_discount"] = df_oi_merged["order_discount"].fillna(0)
            order_line_sum = df_oi_merged.groupby("order_id")["line_total"].transform("sum")
            alloc_disc = np.where(
                (order_line_sum > 0) & (df_oi_merged["order_discount"] > 0),
                np.floor(df_oi_merged["order_discount"] * df_oi_merged["line_total"] / order_line_sum).astype(np.int64),
                0,
            )
            df_oi_merged["line_net_rev"] = (df_oi_merged["line_total"] - alloc_disc).astype(np.int64)
            order_item_net_rev_map = dict(zip(df_oi_merged["id"].astype(np.int64), df_oi_merged["line_net_rev"]))
        else:
            order_item_net_rev_map = dict(zip(df_order_items["id"].astype(np.int64), df_order_items["line_total"].astype(np.int64)))

    # -------------------------------------------------------------------------
    # 3. VECTORIZED XỬ LÝ DOANH SỐ BÁN HÀNG (QTY_SOLD, REV_SOLD)
    # -------------------------------------------------------------------------
    valid_orders = df_orders[
        df_orders["status"].isin(["COMPLETED", "RETURNED"]) & df_orders["completed_at"].notna()
    ].copy()

    df_sales_agg = pd.DataFrame(columns=["sale_date", "branch_id", "product_id", "qty_sold", "rev_sold"])

    if not valid_orders.empty:
        valid_orders["sale_date"] = _ensure_vn_timezone(valid_orders["completed_at"]).dt.date
        valid_orders = valid_orders[
            (valid_orders["sale_date"] >= start_date) & (valid_orders["sale_date"] <= end_date)
        ]

        if not valid_orders.empty and not df_order_items.empty:
            df_valid_items = df_order_items.merge(
                valid_orders[["id", "branch_id", "sale_date"]].rename(columns={"id": "order_id"}),
                on="order_id",
                how="inner",
            )
            if not df_valid_items.empty:
                df_valid_items["line_net_rev"] = df_valid_items["id"].map(order_item_net_rev_map).fillna(df_valid_items["line_total"]).astype(np.int64)
                df_sales_agg = df_valid_items.groupby(
                    ["sale_date", "branch_id", "product_id"], as_index=False
                ).agg(
                    qty_sold=("quantity", "sum"),
                    rev_sold=("line_net_rev", "sum"),
                )

    # -------------------------------------------------------------------------
    # 4. VECTORIZED XỬ LÝ TRẢ HÀNG (QTY_RETURNED, REFUND)
    # -------------------------------------------------------------------------
    valid_returns = df_returns[
        (df_returns["status"] == "APPROVED") & df_returns["approved_at"].notna()
    ].copy()

    df_returns_agg = pd.DataFrame(columns=["sale_date", "branch_id", "product_id", "qty_returned", "refund"])

    if not valid_returns.empty:
        valid_returns["return_date"] = _ensure_vn_timezone(valid_returns["approved_at"]).dt.date
        valid_returns = valid_returns[
            (valid_returns["return_date"] >= start_date) & (valid_returns["return_date"] <= end_date)
        ]

        if not valid_returns.empty and not df_return_items.empty:
            df_valid_ret_items = df_return_items.merge(
                valid_returns[["id", "branch_id", "return_date"]].rename(columns={"id": "return_id"}),
                on="return_id",
                how="inner",
            )
            if not df_valid_ret_items.empty:
                df_merged_ret = df_valid_ret_items.merge(
                    df_order_items[["id", "product_id", "quantity", "line_total"]].rename(
                        columns={"id": "order_item_id", "quantity": "orig_quantity", "line_total": "orig_line_total"}
                    ),
                    on="order_item_id",
                    how="inner",
                )
                if not df_merged_ret.empty:
                    # Tính tiền hoàn trả cho từng dòng
                    df_merged_ret["orig_net_rev"] = df_merged_ret["order_item_id"].map(order_item_net_rev_map).fillna(df_merged_ret["orig_line_total"])
                    df_merged_ret["refund_line"] = np.where(
                        df_merged_ret["orig_quantity"] > 0,
                        np.floor((df_merged_ret["quantity"] / df_merged_ret["orig_quantity"]) * df_merged_ret["orig_net_rev"]).astype(np.int64),
                        0,
                    )
                    df_returns_agg = df_merged_ret.groupby(
                        ["return_date", "branch_id", "product_id"], as_index=False
                    ).agg(
                        qty_returned=("quantity", "sum"),
                        refund=("refund_line", "sum"),
                    ).rename(columns={"return_date": "sale_date"})

    # -------------------------------------------------------------------------
    # 5. VECTORIZED XỬ LÝ KHUYẾN MẠI (PROMO_FLAG, PROMO_DISCOUNT_PCT)
    # -------------------------------------------------------------------------
    df_promo_agg = pd.DataFrame(columns=["sale_date", "branch_id", "product_id", "promo_flag", "promo_discount_pct"])

    if not df_promotions.empty and not df_promo_branches.empty and not df_promo_products.empty:
        valid_promos = df_promotions[
            (df_promotions["level"] == "ITEM") & (df_promotions["status"] != "DRAFT")
        ].copy()

        if not valid_promos.empty:
            valid_promos["start_dt_vn"] = _ensure_vn_timezone(valid_promos["start_at"])
            valid_promos["end_dt_vn"] = _ensure_vn_timezone(valid_promos["end_at"])

            product_price_map = active_products.set_index("id")["sale_price"].to_dict()

            promo_expanded = valid_promos.merge(df_promo_branches, left_on="id", right_on="promotion_id")
            promo_expanded = promo_expanded.merge(df_promo_products, left_on="id", right_on="promotion_id")

            # Lọc các khuyến mại có thời gian giao thoa với [start_date, end_date]
            relevant_promos = promo_expanded[
                (promo_expanded["start_dt_vn"].dt.date <= end_date)
                & (promo_expanded["end_dt_vn"].dt.date >= start_date)
            ]

            promo_records = []
            for _, pr in relevant_promos.iterrows():
                p_start = pr["start_dt_vn"].date()
                p_end = pr["end_dt_vn"].date()
                b_id = int(pr["branch_id"])
                p_id = int(pr["product_id"])
                p_type = str(pr["type"])
                p_val = float(pr["value"])

                if p_type == "PERCENT":
                    discount_pct = p_val
                else:  # AMOUNT
                    sale_price = product_price_map.get(p_id, 0)
                    if sale_price > 0:
                        discount_pct = min(100.0, round((p_val / sale_price) * 100.0, 2))
                    else:
                        discount_pct = 0.0

                cur_start = max(start_date, p_start)
                cur_end = min(end_date, p_end)
                cur_d = cur_start
                while cur_d <= cur_end:
                    promo_records.append({
                        "sale_date": cur_d,
                        "branch_id": b_id,
                        "product_id": p_id,
                        "discount_pct": discount_pct,
                    })
                    cur_d += timedelta(days=1)

            if promo_records:
                df_promo_raw = pd.DataFrame(promo_records)
                # Nhiều KM cùng ngày: lấy MAX phần trăm giảm giá (S4c)
                df_promo_agg = df_promo_raw.groupby(
                    ["sale_date", "branch_id", "product_id"], as_index=False
                ).agg(promo_discount_pct=("discount_pct", "max"))
                df_promo_agg["promo_flag"] = True

    # -------------------------------------------------------------------------
    # 6. VECTORIZED XỬ LÝ STOCKOUT (HẾT HÀNG) & PROVENANCE (#432)
    # -------------------------------------------------------------------------
    df_stockout_agg = pd.DataFrame(columns=["sale_date", "branch_id", "product_id", "stockout_status", "stockout"])
    stockout_records = []
    sku_to_id_map = (
        active_products.set_index("sku")["id"].to_dict()
        if "sku" in active_products.columns
        else {}
    )
    is_ledger_mode = False
    resolved_stockout_source = stockout_source

    if isinstance(stockout_schedule_data, dict) and stockout_schedule_data.get("kind") in (
        "ledger_status_df",
        "ledger_raw",
    ):
        is_ledger_mode = True
        resolved_stockout_source = stockout_schedule_data.get("source") or stockout_source or STOCKOUT_SOURCE_DB
        if stockout_schedule_data.get("kind") == "ledger_raw":
            df_stockout_agg = compute_daily_stockout_from_ledger(
                branch_ids=branch_ids,
                product_ids=product_ids,
                start_date=start_date,
                end_date=end_date,
                df_opening=stockout_schedule_data.get("df_opening"),
                df_transactions=stockout_schedule_data.get("df_transactions"),
            )
        else:
            df_ledger = stockout_schedule_data.get("df_status")
            if isinstance(df_ledger, pd.DataFrame) and not df_ledger.empty:
                df_stockout_agg = df_ledger[
                    ["sale_date", "branch_id", "product_id", "stockout_status", "stockout"]
                ].copy()
                if pd.api.types.is_datetime64_any_dtype(df_stockout_agg["sale_date"]):
                    df_stockout_agg["sale_date"] = df_stockout_agg["sale_date"].dt.date
                df_stockout_agg["branch_id"] = df_stockout_agg["branch_id"].astype(np.int64)
                df_stockout_agg["product_id"] = df_stockout_agg["product_id"].astype(np.int64)
                df_stockout_agg = df_stockout_agg.drop_duplicates(
                    subset=["sale_date", "branch_id", "product_id"], keep="last"
                )
    elif isinstance(stockout_schedule_data, pd.DataFrame):
        if stockout_source == STOCKOUT_SOURCE_DB:
            is_ledger_mode = True
        resolved_stockout_source = stockout_source or STOCKOUT_SOURCE_JSON
        if not stockout_schedule_data.empty:
            df_stockout_agg = stockout_schedule_data[
                ["sale_date", "branch_id", "product_id", "stockout_status", "stockout"]
            ].copy()
            if pd.api.types.is_datetime64_any_dtype(df_stockout_agg["sale_date"]):
                df_stockout_agg["sale_date"] = df_stockout_agg["sale_date"].dt.date
            df_stockout_agg["branch_id"] = df_stockout_agg["branch_id"].astype(np.int64)
            df_stockout_agg["product_id"] = df_stockout_agg["product_id"].astype(np.int64)
            df_stockout_agg = df_stockout_agg.drop_duplicates(
                subset=["sale_date", "branch_id", "product_id"], keep="last"
            )
    elif isinstance(stockout_schedule_data, set):
        if stockout_source == STOCKOUT_SOURCE_DB:
            is_ledger_mode = True
        resolved_stockout_source = stockout_source or STOCKOUT_SOURCE_JSON
        for d_val, b_id, p_id in stockout_schedule_data:
            if start_date <= d_val <= end_date:
                stockout_records.append({
                    "sale_date": d_val,
                    "branch_id": int(b_id),
                    "product_id": int(p_id),
                    "stockout_status": STOCKOUT_STATUS_FULL_DAY,
                    "stockout": True,
                })
    elif isinstance(stockout_schedule_data, list):
        resolved_stockout_source = stockout_source or STOCKOUT_SOURCE_JSON
        for item in stockout_schedule_data:
            d_val = item.get("date")
            if d_val is None:
                continue
            if isinstance(d_val, str):
                d_val = date.fromisoformat(d_val)
            if start_date <= d_val <= end_date:
                p_id = item.get("product_id")
                if p_id is None and "sku" in item:
                    p_id = sku_to_id_map.get(item["sku"])
                if p_id is not None:
                    mode_raw = str(item.get("mode", "FULL_DAY")).strip().upper()
                    stk_status = (
                        STOCKOUT_STATUS_PARTIAL_DAY
                        if mode_raw in ("MID_DAY", "PARTIAL_DAY")
                        else STOCKOUT_STATUS_FULL_DAY
                    )
                    stockout_records.append({
                        "sale_date": d_val,
                        "branch_id": int(item["branch_id"]),
                        "product_id": int(p_id),
                        "stockout_status": stk_status,
                        "stockout": True,
                    })

    if resolved_stockout_source is None:
        resolved_stockout_source = STOCKOUT_SOURCE_DB if is_ledger_mode else STOCKOUT_SOURCE_JSON

    if stockout_records:
        df_stockout_agg = pd.DataFrame(stockout_records).drop_duplicates(
            subset=["sale_date", "branch_id", "product_id"]
        )

    # -------------------------------------------------------------------------
    # 7. GHÉP TOÀN BỘ VÀO KHUNG CƠ SỞ (VECTORIZED LEFT MERGE)
    # -------------------------------------------------------------------------
    # Merge Sales
    if not df_sales_agg.empty:
        df_base = df_base.merge(df_sales_agg, on=["sale_date", "branch_id", "product_id"], how="left")
    else:
        df_base["qty_sold"] = 0
        df_base["rev_sold"] = 0
    df_base["qty_sold"] = df_base["qty_sold"].fillna(0).astype(np.int32)
    df_base["rev_sold"] = df_base["rev_sold"].fillna(0).astype(np.int64)

    # Merge Returns
    if not df_returns_agg.empty:
        df_base = df_base.merge(df_returns_agg, on=["sale_date", "branch_id", "product_id"], how="left")
    else:
        df_base["qty_returned"] = 0
        df_base["refund"] = 0
    df_base["qty_returned"] = df_base["qty_returned"].fillna(0).astype(np.int32)
    df_base["refund"] = df_base["refund"].fillna(0).astype(np.int64)

    # Tính qty_net và revenue: GREATEST(0, rev_sold - refund)
    df_base["qty_net"] = (df_base["qty_sold"] - df_base["qty_returned"]).astype(np.int32)
    df_base["revenue"] = np.maximum(0, df_base["rev_sold"] - df_base["refund"]).astype(np.int64)

    # Merge Promotions
    if not df_promo_agg.empty:
        df_base = df_base.merge(df_promo_agg, on=["sale_date", "branch_id", "product_id"], how="left")
    else:
        df_base["promo_flag"] = False
        df_base["promo_discount_pct"] = 0.0
    df_base["promo_flag"] = df_base["promo_flag"].fillna(False).astype(bool)
    df_base["promo_discount_pct"] = df_base["promo_discount_pct"].fillna(0.0).round(2).astype(np.float64)

    # Merge Stockouts & giữ rõ trạng thái UNKNOWN (boolean nullable -> pd.NA) khi thiếu lịch sử
    use_nullable_unknown = bool(is_ledger_mode or resolved_stockout_source == STOCKOUT_SOURCE_MISSING_OVERRIDE)
    default_unmatched_status = STOCKOUT_STATUS_UNKNOWN if use_nullable_unknown else STOCKOUT_STATUS_NONE
    if not df_stockout_agg.empty:
        df_base = df_base.merge(df_stockout_agg, on=["sale_date", "branch_id", "product_id"], how="left")
        df_base["stockout_status"] = df_base["stockout_status"].fillna(default_unmatched_status).astype(str)
    else:
        df_base["stockout"] = pd.NA if use_nullable_unknown else False
        df_base["stockout_status"] = default_unmatched_status

    if use_nullable_unknown:
        df_base["stockout"] = df_base["stockout"].astype("boolean")
        df_base.loc[df_base["stockout_status"] == STOCKOUT_STATUS_UNKNOWN, "stockout"] = pd.NA
    else:
        df_base["stockout"] = df_base["stockout"].fillna(False).astype(bool)
    df_base["stockout_source"] = resolved_stockout_source

    # Sắp xếp và chọn đúng thứ tự cột
    column_order = [
        "sale_date",
        "branch_id",
        "product_id",
        "qty_sold",
        "qty_returned",
        "qty_net",
        "revenue",
        "promo_flag",
        "promo_discount_pct",
        "stockout",
        "stockout_status",
        "stockout_source",
    ]
    df_result = df_base[column_order].sort_values(by=["sale_date", "branch_id", "product_id"]).reset_index(drop=True)

    return df_result


# ==============================================================================
# 2. PROVIDER LỊCH STOCKOUT (DỄ DÀNG THAY THẾ)
# ==============================================================================


class StockoutScheduleProvider:
    """Provider nguồn dữ liệu stockout từ file JSON demo/seed.
    
    Hỗ trợ đối số allow_missing để tránh fail thầm lặng (Fix điểm 1).
    """

    @staticmethod
    def load_schedule(
        json_path: Optional[Path] = None,
        allow_missing: bool = False,
    ) -> List[Dict[str, Any]]:
        """Đọc danh sách sự kiện stockout từ file JSON."""
        if json_path is None:
            json_path = _SERVICE_DIR / "data" / "stockout_schedule.json"
        if not json_path.exists():
            if not allow_missing:
                raise FileNotFoundError(
                    f"Không tìm thấy file nguồn lịch stockout tại: '{json_path}'. "
                    "Mô hình dự báo cần cờ stockout chính xác để tránh coi ngày hết hàng là không có nhu cầu. "
                    "Hãy sinh dữ liệu demo hoặc truyền cờ --allow-missing-stockout để tiếp tục."
                )
            logger.warning(
                f"[CẢNH BÁO] Không tìm thấy file lịch stockout tại '{json_path}'. "
                "Đánh dấu stockout_status=UNKNOWN (cờ stockout DB=False) do bật --allow-missing-stockout."
            )
            return []
        with open(json_path, "r", encoding="utf-8") as f:
            return json.load(f)


class InventoryTransactionStockoutProvider:
    """Provider suy cờ stockout cả ngày VN từ bảng inventory_transaction trong PostgreSQL (#432)."""

    @staticmethod
    def load_ledger_daily_statuses(
        conn: Any,
        start_date: date,
        end_date: date,
        branch_ids: Optional[Sequence[int]] = None,
        product_ids: Optional[Sequence[int]] = None,
    ) -> Dict[str, Any]:
        """Đọc opening balance tại start_ts và chuỗi giao dịch trong [start_ts, end_ts) từ PostgreSQL."""
        start_ts = datetime.combine(start_date, time.min, tzinfo=TIMEZONE_VN)
        end_ts = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=TIMEZONE_VN)

        df_opening = _read_sql_df(
            """
            SELECT DISTINCT ON (branch_id, product_id)
                id,
                branch_id,
                product_id,
                (on_hand_after - reserved_after) AS available_after,
                created_at
            FROM inventory_transaction
            WHERE created_at <= %s
            ORDER BY branch_id, product_id, created_at DESC, id DESC;
            """,
            conn,
            (start_ts,),
        )
        df_transactions = _read_sql_df(
            """
            SELECT
                id,
                branch_id,
                product_id,
                (on_hand_after - reserved_after) AS available_after,
                created_at
            FROM inventory_transaction
            WHERE created_at > %s AND created_at < %s
            ORDER BY branch_id, product_id, created_at ASC, id ASC;
            """,
            conn,
            (start_ts, end_ts),
        )

        if branch_ids is not None and product_ids is not None:
            df_status = compute_daily_stockout_from_ledger(
                branch_ids=branch_ids,
                product_ids=product_ids,
                start_date=start_date,
                end_date=end_date,
                df_opening=df_opening,
                df_transactions=df_transactions,
            )
            return {
                "kind": "ledger_status_df",
                "source": STOCKOUT_SOURCE_DB,
                "df_status": df_status,
                "opening_row_count": int(len(df_opening)),
                "in_window_tx_count": int(len(df_transactions)),
            }

        return {
            "kind": "ledger_raw",
            "source": STOCKOUT_SOURCE_DB,
            "df_opening": df_opening,
            "df_transactions": df_transactions,
            "opening_row_count": int(len(df_opening)),
            "in_window_tx_count": int(len(df_transactions)),
        }

    @staticmethod
    def load_schedule_from_db(conn: Any, start_date: date, end_date: date) -> Set[Tuple[date, int, int]]:
        """Trả tập (sale_date, branch_id, product_id) hết hàng cả ngày VN để tương thích API cũ."""
        payload = InventoryTransactionStockoutProvider.load_ledger_daily_statuses(conn, start_date, end_date)
        df_opening = payload["df_opening"]
        df_transactions = payload["df_transactions"]

        pair_branches: Set[int] = set()
        pair_products: Set[int] = set()
        for df_part in (df_opening, df_transactions):
            if df_part is not None and not df_part.empty:
                pair_branches.update(int(b) for b in df_part["branch_id"].unique())
                pair_products.update(int(p) for p in df_part["product_id"].unique())

        if not pair_branches or not pair_products:
            return set()

        df_status = compute_daily_stockout_from_ledger(
            branch_ids=sorted(pair_branches),
            product_ids=sorted(pair_products),
            start_date=start_date,
            end_date=end_date,
            df_opening=df_opening,
            df_transactions=df_transactions,
        )
        full_days = df_status[df_status["stockout_status"] == STOCKOUT_STATUS_FULL_DAY]
        return {
            (r_date, int(b_id), int(p_id))
            for r_date, b_id, p_id in zip(full_days["sale_date"], full_days["branch_id"], full_days["product_id"])
        }


# ==============================================================================
# 3. LỚP ĐIỀU PHỐI NẠP DB (DATABASE INGESTION PIPELINE)
# ==============================================================================


def _read_sql_df(sql: str, conn: Any, params: Optional[Any] = None) -> pd.DataFrame:
    """Đọc dữ liệu từ PostgreSQL qua cursor psycopg 3 và trả về pandas DataFrame an toàn."""
    with conn.cursor() as cur:
        cur.execute(sql, params)
        if cur.description is None:
            return pd.DataFrame()
        columns = [col[0] for col in cur.description]
        records = cur.fetchall()
        return pd.DataFrame(records, columns=columns)


def get_daily_sales_schema_capabilities(conn: Any) -> Dict[str, bool]:
    """Kiểm tra schema bảng daily_sales có cột mở rộng (stockout_status, stockout_source, nullable stockout) hay chưa."""
    caps = {
        "has_stockout_status": False,
        "has_stockout_source": False,
        "stockout_nullable": False,
    }
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'daily_sales'
                  AND column_name IN ('stockout', 'stockout_status', 'stockout_source');
                """
            )
            rows = cur.fetchall()
            if not isinstance(rows, (list, tuple)):
                return caps
            for col_name, is_nullable in rows:
                if col_name == "stockout":
                    caps["stockout_nullable"] = str(is_nullable).upper() == "YES"
                elif col_name == "stockout_status":
                    caps["has_stockout_status"] = True
                elif col_name == "stockout_source":
                    caps["has_stockout_source"] = True
    except Exception:
        return caps
    return caps


class DailySalesPipeline:
    """Lớp quản lý trích xuất dữ liệu, tổng hợp và nạp bảng daily_sales (Idempotent)."""

    def __init__(
        self,
        stockout_provider: Any = StockoutScheduleProvider,
        allow_missing_stockout: bool = False,
        stockout_source: str = "json",
        stockout_policy: Optional[str] = None,
    ):
        self.stockout_provider = stockout_provider
        self.allow_missing_stockout = allow_missing_stockout
        self.stockout_source = stockout_source
        env_policy = os.environ.get("FORECAST_STOCKOUT_HISTORY_POLICY")
        self.stockout_policy = normalize_stockout_policy(
            stockout_policy if stockout_policy is not None else env_policy,
            default=STOCKOUT_POLICY_BLOCK,
        )

    def fetch_raw_data_from_db(self, conn, start_date: date, end_date: date) -> Dict[str, pd.DataFrame]:
        """Trích xuất dữ liệu thô từ PostgreSQL bằng câu lệnh SELECT tham số hóa (chống SQL Injection).
        
        Đẩy điều kiện lọc thời gian theo giờ Việt Nam xuống thẳng database để tối ưu RAM và I/O.
        """
        start_ts = datetime.combine(start_date, time.min, tzinfo=TIMEZONE_VN)
        end_ts = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=TIMEZONE_VN)
        sql_params = {"start_ts": start_ts, "end_ts": end_ts}

        # Đọc chi nhánh và sản phẩm đang hoạt động
        df_branches = _read_sql_df("SELECT id, code, is_active FROM branch WHERE is_active = TRUE;", conn)
        df_products = _read_sql_df("SELECT id, sku, sale_price, is_active FROM product WHERE is_active = TRUE;", conn)

        # Đọc đơn hàng COMPLETED hoặc RETURNED trong khoảng ngày (hoặc được phiếu trả tham chiếu)
        df_orders = _read_sql_df(
            """
            SELECT id, branch_id, status, completed_at, subtotal, discount, total
            FROM sales_order
            WHERE (status IN ('COMPLETED', 'RETURNED') AND completed_at >= %(start_ts)s AND completed_at < %(end_ts)s)
               OR id IN (
                   SELECT rd.order_id FROM return_document rd
                   WHERE rd.status = 'APPROVED'
                     AND rd.approved_at >= %(start_ts)s AND rd.approved_at < %(end_ts)s
               );
            """,
            conn,
            sql_params,
        )

        # Đọc dòng đơn cho các đơn hàng liên quan
        df_order_items = _read_sql_df(
            """
            SELECT oi.id, oi.order_id, oi.product_id, oi.quantity, oi.unit_price, oi.discount, oi.line_total
            FROM order_item oi
            WHERE oi.order_id IN (
                SELECT id FROM sales_order
                WHERE status IN ('COMPLETED', 'RETURNED')
                  AND completed_at >= %(start_ts)s AND completed_at < %(end_ts)s
            )
            OR oi.id IN (
                SELECT ri.order_item_id FROM return_item ri
                JOIN return_document rd ON ri.return_id = rd.id
                WHERE rd.status = 'APPROVED'
                  AND rd.approved_at >= %(start_ts)s AND rd.approved_at < %(end_ts)s
            );
            """,
            conn,
            sql_params,
        )

        # Đọc phiếu trả APPROVED trong khoảng ngày
        df_returns = _read_sql_df(
            """
            SELECT id, order_id, branch_id, status, approved_at, refund_amount
            FROM return_document
            WHERE status = 'APPROVED'
              AND approved_at >= %(start_ts)s AND approved_at < %(end_ts)s;
            """,
            conn,
            sql_params,
        )

        # Đọc dòng trả cho các phiếu trả liên quan
        df_return_items = _read_sql_df(
            """
            SELECT ri.id, ri.return_id, ri.order_item_id, ri.quantity, ri.condition
            FROM return_item ri
            JOIN return_document rd ON ri.return_id = rd.id
            WHERE rd.status = 'APPROVED'
              AND rd.approved_at >= %(start_ts)s AND rd.approved_at < %(end_ts)s;
            """,
            conn,
            sql_params,
        )

        # Đọc khuyến mại cấp ITEM có thời gian giao thoa với khoảng ngày
        df_promotions = _read_sql_df(
            """
            SELECT id, code, type, level, value, start_at, end_at, status
            FROM promotion
            WHERE level = 'ITEM' AND status <> 'DRAFT'
              AND start_at < %(end_ts)s AND end_at >= %(start_ts)s;
            """,
            conn,
            sql_params,
        )

        # Đọc liên kết KM
        df_promo_branches = _read_sql_df(
            """
            SELECT pb.promotion_id, pb.branch_id
            FROM promotion_branch pb
            JOIN promotion p ON pb.promotion_id = p.id
            WHERE p.level = 'ITEM' AND p.status <> 'DRAFT'
              AND p.start_at < %(end_ts)s AND p.end_at >= %(start_ts)s;
            """,
            conn,
            sql_params,
        )
        df_promo_products = _read_sql_df(
            """
            SELECT pp.promotion_id, pp.product_id
            FROM promotion_product pp
            JOIN promotion p ON pp.promotion_id = p.id
            WHERE p.level = 'ITEM' AND p.status <> 'DRAFT'
              AND p.start_at < %(end_ts)s AND p.end_at >= %(start_ts)s;
            """,
            conn,
            sql_params,
        )

        return {
            "df_orders": df_orders,
            "df_order_items": df_order_items,
            "df_returns": df_returns,
            "df_return_items": df_return_items,
            "df_promotions": df_promotions,
            "df_promo_branches": df_promo_branches,
            "df_promo_products": df_promo_products,
            "df_branches": df_branches,
            "df_products": df_products,
        }

    def load_dataframe_to_db(self, conn, df_daily_sales: pd.DataFrame) -> int:
        """Nạp dữ liệu vào bảng daily_sales qua bảng tạm + COPY (psycopg 3) + ON CONFLICT DO UPDATE (Idempotent)."""
        if df_daily_sales.empty:
            return 0

        caps = get_daily_sales_schema_capabilities(conn)
        use_extended = caps["has_stockout_status"] and caps["has_stockout_source"]
        allow_null_stockout = use_extended and caps["stockout_nullable"]

        has_unknown_na = bool(df_daily_sales["stockout"].isna().any()) if "stockout" in df_daily_sales.columns else False
        if has_unknown_na and not allow_null_stockout:
            logger.warning(
                "Bảng daily_sales trên DB hiện tại chưa có cột stockout nullable/provenance; "
                "tạm ghi false cho các ô UNKNOWN (khuyến nghị nâng cấp schema khi Lead/Backend áp dụng migration)."
            )

        # Chuẩn bị buffer CSV trong bộ nhớ
        csv_buffer = io.StringIO()
        has_status_col = "stockout_status" in df_daily_sales.columns
        has_source_col = "stockout_source" in df_daily_sales.columns

        for _, row in df_daily_sales.iterrows():
            d_str = row["sale_date"].isoformat() if isinstance(row["sale_date"], date) else str(row["sale_date"])
            p_flag_str = "true" if row["promo_flag"] else "false"
            raw_stk = row["stockout"]
            if pd.isna(raw_stk):
                stk_str = "" if allow_null_stockout else "false"
            else:
                stk_str = "true" if bool(raw_stk) else "false"

            if use_extended:
                status_val = str(row["stockout_status"]) if has_status_col and not pd.isna(row["stockout_status"]) else STOCKOUT_STATUS_UNKNOWN
                source_val = str(row["stockout_source"]) if has_source_col and not pd.isna(row["stockout_source"]) else STOCKOUT_SOURCE_UNKNOWN
                csv_buffer.write(
                    f"{d_str},{row['branch_id']},{row['product_id']},{row['qty_sold']},{row['qty_returned']},"
                    f"{row['qty_net']},{row['revenue']},{p_flag_str},{row['promo_discount_pct']:.2f},{stk_str},"
                    f"{status_val},{source_val}\n"
                )
            else:
                csv_buffer.write(
                    f"{d_str},{row['branch_id']},{row['product_id']},{row['qty_sold']},{row['qty_returned']},"
                    f"{row['qty_net']},{row['revenue']},{p_flag_str},{row['promo_discount_pct']:.2f},{stk_str}\n"
                )
        csv_buffer.seek(0)

        with conn.cursor() as cur:
            if use_extended:
                null_clause = "" if allow_null_stockout else " NOT NULL"
                cur.execute(
                    f"""
                    CREATE TEMP TABLE stage_daily_sales (
                        sale_date DATE NOT NULL,
                        branch_id BIGINT NOT NULL,
                        product_id BIGINT NOT NULL,
                        qty_sold INT NOT NULL,
                        qty_returned INT NOT NULL,
                        qty_net INT NOT NULL,
                        revenue BIGINT NOT NULL,
                        promo_flag BOOLEAN NOT NULL,
                        promo_discount_pct NUMERIC(5,2) NOT NULL,
                        stockout BOOLEAN{null_clause},
                        stockout_status VARCHAR(16) NOT NULL,
                        stockout_source VARCHAR(32) NOT NULL
                    ) ON COMMIT DROP;
                    """
                )
                with cur.copy(
                    """
                    COPY stage_daily_sales (
                        sale_date, branch_id, product_id,
                        qty_sold, qty_returned, qty_net, revenue,
                        promo_flag, promo_discount_pct, stockout,
                        stockout_status, stockout_source
                    ) FROM STDIN WITH (FORMAT csv, HEADER false, NULL '');
                    """
                ) as copy:
                    copy.write(csv_buffer.getvalue())

                cur.execute(
                    """
                    INSERT INTO daily_sales (
                        sale_date, branch_id, product_id,
                        qty_sold, qty_returned, qty_net, revenue,
                        promo_flag, promo_discount_pct, stockout,
                        stockout_status, stockout_source
                    )
                    SELECT
                        sale_date, branch_id, product_id,
                        qty_sold, qty_returned, qty_net, revenue,
                        promo_flag, promo_discount_pct, stockout,
                        stockout_status, stockout_source
                    FROM stage_daily_sales
                    ON CONFLICT (sale_date, branch_id, product_id) DO UPDATE SET
                        qty_sold = EXCLUDED.qty_sold,
                        qty_returned = EXCLUDED.qty_returned,
                        qty_net = EXCLUDED.qty_net,
                        revenue = EXCLUDED.revenue,
                        promo_flag = EXCLUDED.promo_flag,
                        promo_discount_pct = EXCLUDED.promo_discount_pct,
                        stockout = EXCLUDED.stockout,
                        stockout_status = EXCLUDED.stockout_status,
                        stockout_source = EXCLUDED.stockout_source;
                    """
                )
            else:
                cur.execute(
                    """
                    CREATE TEMP TABLE stage_daily_sales (
                        sale_date DATE NOT NULL,
                        branch_id BIGINT NOT NULL,
                        product_id BIGINT NOT NULL,
                        qty_sold INT NOT NULL,
                        qty_returned INT NOT NULL,
                        qty_net INT NOT NULL,
                        revenue BIGINT NOT NULL,
                        promo_flag BOOLEAN NOT NULL,
                        promo_discount_pct NUMERIC(5,2) NOT NULL,
                        stockout BOOLEAN NOT NULL
                    ) ON COMMIT DROP;
                    """
                )
                with cur.copy(
                    """
                    COPY stage_daily_sales (
                        sale_date, branch_id, product_id,
                        qty_sold, qty_returned, qty_net, revenue,
                        promo_flag, promo_discount_pct, stockout
                    ) FROM STDIN WITH (FORMAT csv, HEADER false);
                    """
                ) as copy:
                    copy.write(csv_buffer.getvalue())

                cur.execute(
                    """
                    INSERT INTO daily_sales (
                        sale_date, branch_id, product_id,
                        qty_sold, qty_returned, qty_net, revenue,
                        promo_flag, promo_discount_pct, stockout
                    )
                    SELECT
                        sale_date, branch_id, product_id,
                        qty_sold, qty_returned, qty_net, revenue,
                        promo_flag, promo_discount_pct, stockout
                    FROM stage_daily_sales
                    ON CONFLICT (sale_date, branch_id, product_id) DO UPDATE SET
                        qty_sold = EXCLUDED.qty_sold,
                        qty_returned = EXCLUDED.qty_returned,
                        qty_net = EXCLUDED.qty_net,
                        revenue = EXCLUDED.revenue,
                        promo_flag = EXCLUDED.promo_flag,
                        promo_discount_pct = EXCLUDED.promo_discount_pct,
                        stockout = EXCLUDED.stockout;
                    """
                )

        conn.commit()
        return len(df_daily_sales)

    def run(
        self,
        start_date: date,
        end_date: date,
        dry_run: bool = False,
        allow_missing_stockout: Optional[bool] = None,
        stockout_source: Optional[str] = None,
        conn: Optional[Any] = None,
        stockout_policy: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Thực thi toàn bộ quy trình tổng hợp."""
        t_start = time_mod.time()
        allow_missing = self.allow_missing_stockout if allow_missing_stockout is None else allow_missing_stockout
        src = self.stockout_source if stockout_source is None else stockout_source
        policy = self.stockout_policy if stockout_policy is None else normalize_stockout_policy(stockout_policy)

        def _execute_with_conn(active_conn: Any) -> Dict[str, Any]:
            # 1. Trích xuất dữ liệu thô
            raw_data = self.fetch_raw_data_from_db(active_conn, start_date, end_date)
            explicit_source: Optional[str] = None

            # 2. Đọc lịch stockout
            if src == "db":
                stockout_schedule = InventoryTransactionStockoutProvider.load_ledger_daily_statuses(
                    active_conn,
                    start_date,
                    end_date,
                )
                explicit_source = STOCKOUT_SOURCE_DB
            elif hasattr(self.stockout_provider, "load_schedule"):
                import inspect
                sig = inspect.signature(self.stockout_provider.load_schedule)
                if "allow_missing" in sig.parameters:
                    stockout_schedule = self.stockout_provider.load_schedule(allow_missing=allow_missing)
                else:
                    stockout_schedule = self.stockout_provider.load_schedule()
                if (
                    self.stockout_provider is StockoutScheduleProvider
                    and allow_missing
                    and stockout_schedule == []
                    and not (_SERVICE_DIR / "data" / "stockout_schedule.json").exists()
                ):
                    explicit_source = STOCKOUT_SOURCE_MISSING_OVERRIDE
                else:
                    explicit_source = STOCKOUT_SOURCE_JSON
            elif callable(self.stockout_provider):
                stockout_schedule = self.stockout_provider()
                explicit_source = STOCKOUT_SOURCE_JSON
            else:
                stockout_schedule = self.stockout_provider
                explicit_source = STOCKOUT_SOURCE_JSON

            # 3. Tính toán DataFrame
            df_result = build_daily_sales(
                df_orders=raw_data["df_orders"],
                df_order_items=raw_data["df_order_items"],
                df_returns=raw_data["df_returns"],
                df_return_items=raw_data["df_return_items"],
                df_promotions=raw_data["df_promotions"],
                df_promo_branches=raw_data["df_promo_branches"],
                df_promo_products=raw_data["df_promo_products"],
                df_branches=raw_data["df_branches"],
                df_products=raw_data["df_products"],
                stockout_schedule_data=stockout_schedule,
                start_date=start_date,
                end_date=end_date,
                stockout_source=explicit_source,
            )

            quality = assess_daily_sales_stockout_quality(df_result, default_source=explicit_source)
            total_rows = len(df_result)
            stats = {
                "total_rows": total_rows,
                "total_qty_sold": int(df_result["qty_sold"].sum()),
                "total_qty_returned": int(df_result["qty_returned"].sum()),
                "total_qty_net": int(df_result["qty_net"].sum()),
                "total_revenue": int(df_result["revenue"].sum()),
                "total_stockout_days": int(df_result["stockout"].fillna(False).sum()),
                "total_promo_days": int(df_result["promo_flag"].sum()),
                "stockout_source": quality["stockout_source"],
                "stockout_definition": quality["stockout_definition"],
                "stockout_full_day_count": quality["full_day_count"],
                "stockout_partial_day_count": quality["partial_day_count"],
                "stockout_in_stock_count": quality["in_stock_count"],
                "stockout_unknown_count": quality["unknown_count"],
                "stockout_coverage_ratio": quality["coverage_ratio"],
                "stockout_data_quality_status": quality["data_quality_status"],
                "data_quality_warnings": quality["warnings"],
            }

            has_history_gap = quality["unknown_count"] > 0 or quality["data_quality_status"] in (
                "MISSING_HISTORY",
                "PARTIAL_HISTORY",
                "MIXED_SOURCE",
            )
            if has_history_gap:
                for warn_msg in quality["warnings"]:
                    logger.warning("[STOCKOUT QUALITY] %s", warn_msg)

            # 4. Kiểm soát chất lượng & Ghi vào CSDL (nếu không dry-run)
            if not dry_run:
                if src == "db" and has_history_gap and policy == STOCKOUT_POLICY_BLOCK:
                    raise InsufficientStockoutHistoryError(
                        "Chặn nạp daily_sales từ nguồn DB do thiếu lịch sử tồn kho "
                        f"(trạng thái={quality['data_quality_status']}, "
                        f"unknown={quality['unknown_count']:,}/{total_rows:,}, "
                        f"độ phủ={quality['coverage_ratio'] * 100:.2f}%). "
                        "Không mặc định gán stockout=False khi thiếu lịch sử; hãy dùng --stockout-source json cho dữ liệu seed/benchmark "
                        "hoặc truyền --stockout-policy warn nếu chỉ kiểm tra quan sát.",
                        quality_summary=quality,
                    )
                self.load_dataframe_to_db(active_conn, df_result)
                stats["status"] = "LOADED_WITH_WARNINGS" if has_history_gap else "LOADED"
            else:
                stats["status"] = "DRY_RUN_WITH_WARNINGS" if has_history_gap else "DRY_RUN"

            stats["elapsed_seconds"] = round(time_mod.time() - t_start, 2)
            return stats

        if conn is not None:
            return _execute_with_conn(conn)
        with get_db_connection() as c:
            return _execute_with_conn(c)


# ==============================================================================
# 4. CẦU NỐI DÒNG LỆNH (CLI INTERFACE)
# ==============================================================================


def resolve_operational_date_range(
    now_dt: Optional[datetime] = None,
    conn: Optional[Any] = None,
) -> Tuple[date, date]:
    """Tính toán khoảng ngày vận hành động (Operational Date Range) theo múi giờ Asia/Ho_Chi_Minh (Issue #417).

    Quy ước:
    - end_date mặc định là hết ngày T - 1 (hôm qua theo giờ VN).
    - start_date:
      + Nếu có conn và bảng daily_sales đã có dữ liệu (MAX(sale_date) = max_d):
        start_date = max(config.START_DATE.date(), max_d - timedelta(days=7))
        để chạy cập nhật gia tăng (incremental) bao phủ cửa sổ trả hàng 7 ngày.
      + Nếu daily_sales trống hoặc không có conn:
        start_date = min(config.START_DATE.date(), end_date - timedelta(days=364))
        để đảm bảo đủ dữ liệu lịch sử huấn luyện tới ngày T - 1.
      + Đảm bảo start_date <= end_date.
    """
    current_time = now_dt or datetime.now(TIMEZONE_VN)
    today_vn = current_time.date()
    end_date = today_vn - timedelta(days=1)

    start_date: Optional[date] = None
    if conn is not None:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT MIN(sale_date), MAX(sale_date) FROM daily_sales;")
                row = cur.fetchone()
                if row and len(row) > 1 and row[1] is not None:
                    max_d = row[1]
                    if isinstance(max_d, datetime):
                        max_d = max_d.date()
                    elif isinstance(max_d, str):
                        try:
                            max_d = date.fromisoformat(max_d)
                        except ValueError:
                            max_d = None
                    if isinstance(max_d, date):
                        start_date = max_d - timedelta(days=7)
        except Exception:
            start_date = None

    if start_date is None or not isinstance(start_date, date):
        hist_start = config.START_DATE.date()
        start_date = min(hist_start, end_date - timedelta(days=364))

    if start_date > end_date:
        start_date = end_date

    return start_date, end_date


def parse_args(args: Optional[List[str]] = None) -> argparse.Namespace:
    """Phân tích đối số dòng lệnh CLI (Issue #109, cập nhật động Issue #417)."""
    parser = argparse.ArgumentParser(description="Pipeline tổng hợp bảng daily_sales (Issue #109, #417)")
    parser.add_argument(
        "--start-date",
        type=lambda s: date.fromisoformat(s),
        default=None,
        help="Ngày bắt đầu (YYYY-MM-DD), mặc định: tự động tính theo lịch sử/vận hành",
    )
    parser.add_argument(
        "--end-date",
        type=lambda s: date.fromisoformat(s),
        default=None,
        help="Ngày kết thúc (YYYY-MM-DD), mặc định: T - 1 (hết hôm qua theo giờ VN)",
    )
    parser.add_argument(
        "--historical-seed",
        "--backtest",
        action="store_true",
        dest="historical_seed",
        help="Sử dụng khoảng ngày lịch sử cố định (01/11/2025 -> 31/10/2026) cho backtest/seed",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Chỉ trích xuất và tính toán số liệu thống kê, không ghi vào CSDL",
    )
    parser.add_argument(
        "--allow-missing-stockout",
        action="store_true",
        help="Cho phép tiếp tục chạy pipeline với cờ stockout=False toàn bộ nếu thiếu file lịch stockout",
    )
    parser.add_argument(
        "--stockout-source",
        choices=["json", "db"],
        default="json",
        help="Nguồn xác định stockout: 'json' (file demo) hoặc 'db' (bảng inventory_transaction). Mặc định: json",
    )
    parser.add_argument(
        "--stockout-policy",
        choices=[STOCKOUT_POLICY_BLOCK, STOCKOUT_POLICY_WARN],
        default=None,
        help="Chính sách khi thiếu lịch sử stockout nguồn DB: 'block' (chặn ghi DB, mặc định) hoặc 'warn' (cảnh báo).",
    )
    parsed = parser.parse_args(args)

    if parsed.historical_seed:
        if parsed.start_date is None:
            parsed.start_date = config.START_DATE.date()
        if parsed.end_date is None:
            parsed.end_date = config.END_DATE.date()
    else:
        if parsed.end_date is None:
            default_start, default_end = resolve_operational_date_range()
            parsed.end_date = default_end
            if parsed.start_date is None:
                parsed.start_date = default_start
        elif parsed.start_date is None:
            parsed.start_date = min(config.START_DATE.date(), parsed.end_date - timedelta(days=364))

    if parsed.start_date > parsed.end_date:
        parsed.start_date = parsed.end_date

    return parsed


def main():
    """Hàm chạy chính từ giao diện dòng lệnh."""
    args = parse_args()
    print("=" * 70)
    print("GREENMART FORECAST-SERVICE: PIPELINE TỔNG HỢP DAILY_SALES (#109, #432)")
    print(f"- Khoảng thời gian: {args.start_date} -> {args.end_date}")
    print(f"- Chế độ chạy: {'DRY RUN (Chỉ đọc & tính toán)' if args.dry_run else 'NẠP CSDL THỰC TẾ'}")
    print(
        f"- Nguồn stockout: {args.stockout_source} "
        f"(allow-missing: {args.allow_missing_stockout}, policy: {args.stockout_policy or 'env/block'})"
    )
    print("=" * 70)

    pipeline = DailySalesPipeline(
        allow_missing_stockout=args.allow_missing_stockout,
        stockout_source=args.stockout_source,
        stockout_policy=args.stockout_policy,
    )
    try:
        stats = pipeline.run(args.start_date, args.end_date, dry_run=args.dry_run)
        print("\n[THÀNH CÔNG] Hoàn tất pipeline tổng hợp daily_sales!")
        print(f"- Trạng thái thực thi: {stats['status']}")
        print(f"- Tổng số dòng: {stats['total_rows']:,}")
        print(f"- Tổng số lượng bán (qty_sold): {stats['total_qty_sold']:,}")
        print(f"- Tổng số lượng trả (qty_returned): {stats['total_qty_returned']:,}")
        print(f"- Tổng bán ròng (qty_net): {stats['total_qty_net']:,}")
        print(f"- Tổng doanh thu thuần (revenue): {stats['total_revenue']:,} VND")
        print(f"- Số dòng có cờ stockout (mask train/eval): {stats['total_stockout_days']:,}")
        print(
            f"- Provenance stockout: nguồn={stats['stockout_source']}, định nghĩa={stats['stockout_definition']}, "
            f"chất lượng={stats['stockout_data_quality_status']}, độ phủ={stats['stockout_coverage_ratio'] * 100:.2f}%"
        )
        print(
            f"  (FULL_DAY={stats['stockout_full_day_count']:,}, PARTIAL_DAY={stats['stockout_partial_day_count']:,}, "
            f"NONE={stats['stockout_in_stock_count']:,}, UNKNOWN={stats['stockout_unknown_count']:,})"
        )
        for warn_msg in stats.get("data_quality_warnings", []):
            print(f"  [CẢNH BÁO DỮ LIỆU] {warn_msg}")
        print(f"- Số dòng có cờ khuyến mại: {stats['total_promo_days']:,}")
        print(f"- Thời gian thực thi: {stats['elapsed_seconds']} giây")
    except Exception as e:
        print(f"\n[LỖI] Pipeline thất bại: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
